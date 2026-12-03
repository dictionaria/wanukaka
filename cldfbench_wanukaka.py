import re
import sys
import copy
import pathlib
import mimetypes
from collections import ChainMap, Counter

from cldfbench import CLDFSpec, Dataset as BaseDataset

from simplepybtex.database import parse_string
from pydictionaria import sfm2cldf
from pydictionaria.preprocess_lib import marker_fallback_sense
from pydictionaria.sfm_lib import Database as SFM

#https://zenodo.org/records/24778660/files/wanukaka-media.zip
MEDIA = '24778660'


def iter_media(media, catalog, checksums):
    checksums = {(r['objid'], r['fname']): r['md5'] for r in checksums}

    for m in media:
        m = dict(m)
        comps = m['Download_URL'].unsplit().split('/')
        objid, fname = comps[-2:]
        fname = pathlib.Path(fname)
        ext = mimetypes.guess_extension(m['Media_Type'])
        assert ext == '.wav'
        m.update(
            ID=checksums[objid, fname.name],
            Name=f"{checksums[objid, fname.name]}{ext}",
            Download_URL=f'https://zenodo.org/records/{MEDIA}/files/wanukaka-media.zip',
            Path_In_Zip=f'media/{objid}/{fname.name}',
        )
        yield m
        for derived in ['web.mp3']:
            d = copy.copy(m)
            d.update(
                ID=checksums[objid, derived],
                Name=f"{checksums[objid, derived]}.mp3",
                Media_Type='audio/mpeg',
                Path_In_Zip=f'media/{objid}/{derived}')
            yield d


def reorganize(sfm):
    """Use this function if you need to manually add or remove entrys from the
    SFM data.

    Takes an SFM database as an argument and returns a modified SFM database.
    """
    return sfm


KNOWN_CROSS_REFERENCES = {
    'Caus', 'Compound', 'Cpart', 'Derivation', 'Gen', 'Idiom', 'Ninst', 'Nug',
    'ParS', 'ParD', 'Part', 'Phase', 'Sim', 'Sound', 'Spec', 'SynL', 'Whole',
}
KNOWN_CF_TYPOS = {
    'Derivaton': 'Derivation',
    'part': 'Part',
}

REF_FIELDS = [
    "Antonym", "Causative", "Compound", "Counterpart", "Derivation",
    "Holonym", "Hypernym", "Hyponym", "Idiom", "Instrument_Noun",
    "Meronym", "Parallelism_Same", "Phase", "Similar", "Sound", "Loan_Synonym",
    "Synonym", "Undergoer_Noun",
]


def fix_crossreference_label(label):
    label = label.strip()
    label = KNOWN_CF_TYPOS.get(label) or label
    assert label in KNOWN_CROSS_REFERENCES, f"Crossref '{label}' not defined in md.json"
    return label


def transform_lf(marker_and_value):
    if marker_and_value[0] == 'lf':
        label, reference = marker_and_value[1].split('=')
        return fix_crossreference_label(label), reference.strip()
    else:
        return marker_and_value


def crossrefs_from_lf(entry):
    return entry.__class__(map(transform_lf, entry))


BIBKEY_MAP = {
    'Gunawan': 'Gunawan2000',
    'Lovestrand et al. 2020': 'LovestrandEtal2020',
    'Mitchell 1988': 'Mitchell1988',
    'Mitchell 2008': 'Mitchell2008',
}


def fix_source(pair):
    if pair[0] == 'bb' or pair[0] == 'source':
        if (bibkey := BIBKEY_MAP.get(pair[1], '').strip()):
            return pair[0], bibkey
        else:
            print(f'\\{pair[0]} {pair[1]}: unknown citation')
            return None
    else:
        return pair


def fix_sources(entry):
    return entry.__class__(filter(None, map(fix_source, entry)))


def preprocess(entry):
    """Use this function if you need to change the contents of an entry before
    any other processing.

    This is run on every entry in the SFM database.
    """
    entry = crossrefs_from_lf(entry)
    entry = marker_fallback_sense(entry, 'de', 'ge')
    entry = marker_fallback_sense(entry, 'gxx', 'gn')
    entry = fix_sources(entry)

    # check if there're multiple meaning descriptions within the same sense
    marker_counts = Counter(m for m, _ in entry)
    if marker_counts.get('ps', 0) < 2:
        if marker_counts.get('sn'):
            assert marker_counts['de'] == marker_counts['sn'] or marker_counts['de'] == marker_counts['sn'] + 1, entry
        else:
            assert marker_counts['de'] < 2, entry

    return entry


def fix_sfx(pair):
    if pair[0] == 'sound':
        return 'sfx', pair[1].replace('D:\\Output1\\', '')
    else:
        return pair


def preprocess_example(example):
    example = example.__class__(map(fix_sfx, example))
    example = fix_sources(example)
    return example


def _remove_inline_markers(val):
    val = re.sub(r'\|fv\{([^}]+)\}', r'‹\1›', val)
    assert not re.search(r'\|\w+\{([^}]+)\}', val)
    return val


def remove_inline_markers(val):
    if isinstance(val, list):
        return list(map(_remove_inline_markers, val))
    else:
        return _remove_inline_markers(val)


class Dataset(BaseDataset):
    dir = pathlib.Path(__file__).parent
    id = "wanukaka"

    def cldf_specs(self):  # A dataset must declare all CLDF sets it creates.
        return CLDFSpec(
            dir=self.cldf_dir,
            module='Dictionary',
            metadata_fname='cldf-metadata.json')

    def cmd_makecldf(self, args):
        """
        Convert the raw data to a CLDF dataset.

        >>> args.writer.objects['LanguageTable'].append(...)
        """

        # read data

        md = self.etc_dir.read_json('md.json')
        properties = md.get('properties') or {}
        language_name = md['language']['name']
        isocode = md['language']['isocode']
        language_id = md['language']['isocode']
        glottocode = md['language']['glottocode']

        marker_map = ChainMap(
            properties.get('marker_map') or {},
            sfm2cldf.DEFAULT_MARKER_MAP)
        entry_sep = properties.get('entry_sep') or sfm2cldf.DEFAULT_ENTRY_SEP
        sfm = SFM(
            self.raw_dir / 'db.sfm',
            marker_map=marker_map,
            entry_sep=entry_sep)

        examples = sfm2cldf.load_examples(self.raw_dir / 'examples.sfm')

        if (self.raw_dir / 'sources.bib').exists():
            sources = parse_string(self.raw_dir.read('sources.bib'), 'bibtex')
        else:
            sources = None

        if (self.etc_dir / 'cdstar.json').exists():
            media_catalog = self.etc_dir.read_json('cdstar.json')
        else:
            media_catalog = {}

        # preprocessing

        sfm = reorganize(sfm)
        sfm.visit(preprocess)
        examples.visit(preprocess_example)

        # processing

        with open(self.dir / 'cldf.log', 'w', encoding='utf-8') as log_file:
            log_name = f'{language_id}.cldf'
            cldf_log = sfm2cldf.make_log(log_name, log_file)

            entries, senses, examples, media = sfm2cldf.process_dataset(
                self.id, language_id, properties,
                sfm, examples, media_catalog=media_catalog,
                glosses_path=self.raw_dir / 'glosses.flextext',
                examples_log_path=self.dir / 'examples.log',
                glosses_log_path=self.dir / 'glosses.log',
                cldf_log=cldf_log)

            # Note: If you want to manipulate the generated CLDF tables before
            # writing them to disk, this would be a good place to do it.
            media = list(
                iter_media(media, media_catalog, self.etc_dir.read_csv('md5sums.csv', dicts=True)))

            # cldf schema

            sfm2cldf.make_cldf_schema(
                args.writer.cldf, properties,
                entries, senses, examples, media)

            sfm2cldf.attach_column_titles(args.writer.cldf, properties)

            print(file=log_file)

            entries = sfm2cldf.ensure_required_columns(
                args.writer.cldf, 'EntryTable', entries, cldf_log)
            senses = sfm2cldf.ensure_required_columns(
                args.writer.cldf, 'SenseTable', senses, cldf_log)
            examples = sfm2cldf.ensure_required_columns(
                args.writer.cldf, 'ExampleTable', examples, cldf_log)
            media = sfm2cldf.ensure_required_columns(
                args.writer.cldf, 'MediaTable', media, cldf_log)

            entries = sfm2cldf.remove_senseless_entries(
                senses, entries, cldf_log)

        entries = [
            {k: remove_inline_markers(v) for k, v in row.items()}
            for row in entries]
        senses = [
            {k: remove_inline_markers(v) for k, v in row.items()}
            for row in senses]
        examples = [
            {k: remove_inline_markers(v) for k, v in row.items()}
            for row in examples]

        # filter invalid crossrefs

        entries_by_id = {e['ID']: e for e in entries}

        def valid_crossref(sense, entry_id):
            if entry_id in entries_by_id:
                return True
            else:
                headword = entries_by_id[sense['Entry_ID']]['Headword']
                msg = f'ERROR \\lx {headword}: unresolved cross-reference: {entry_id}'
                print(msg, file=sys.stderr)
                return False

        for sense in senses:
            for field in REF_FIELDS:
                if (refs := sense.get(field)):
                    sense[field] = [r for r in refs if valid_crossref(sense, r)]

        # output

        if sources:
            args.writer.cldf.add_sources(sources)
        args.writer.cldf.properties['dc:creator'] = sfm2cldf.format_authors(
            md.get('authors') or ())

        language = {
            'ID': language_id,
            'Name': language_name,
            'ISO639P3code': isocode,
            'Glottocode': glottocode,
        }
        args.writer.objects['LanguageTable'] = [language]

        args.writer.objects['EntryTable'] = entries
        args.writer.objects['SenseTable'] = senses
        args.writer.objects['ExampleTable'] = examples
        args.writer.objects['MediaTable'] = media
