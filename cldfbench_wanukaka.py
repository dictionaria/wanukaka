import re
import sys
import copy
import pathlib
import mimetypes
from collections import ChainMap, Counter

from simplepybtex.database import parse_string
from pydictionaria import sfm2cldf
from pydictionaria.preprocess_lib import marker_fallback_sense
from pydictionaria.sfm_lib import Database as SFM
from pydictionaria.dataset import Dataset as BaseDataset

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
        print(f'\\{pair[0]} {pair[1]}: unknown citation')
        return None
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
    if isinstance(val, str):
        val = re.sub(r'\|fv\{([^}]+)\}', r'‹\1›', val)
        assert not re.search(r'\|\w+\{([^}]+)\}', val)
    return val


def remove_inline_markers(val):
    if isinstance(val, list):
        return list(map(_remove_inline_markers, val))
    return _remove_inline_markers(val)


class Dataset(BaseDataset):
    dir = pathlib.Path(__file__).parent
    id = "wanukaka"

    def cmd_makecldf(self, args):
        sfm = self.get_sfm(preprocessor=preprocess)
        examples = sfm2cldf.load_examples(self.raw_dir / 'examples.sfm')
        examples.visit(preprocess_example)

        with self.cldf_log() as cldf_log:
            tables = sfm2cldf.process_dataset(
                self.id,
                self.md.language.id,
                self.md.properties,
                sfm,
                examples,
                media_catalog=self.media_catalog,
                glosses_path=self.raw_dir / 'glosses.flextext',
                examples_log_path=self.dir / 'examples.log',
                glosses_log_path=self.dir / 'glosses.log',
                cldf_log=cldf_log)

            tables.media = list(self.media_catalog.iter_media_rows(self.md.language.id))
            self.media_catalog.add_derived_media_references(tables.entries)
            self.media_catalog.add_derived_media_references(tables.examples)

            self.make_schema(args.writer.cldf, tables)

            tables.ensure_required_columns(args.writer.cldf, cldf_log)
            tables.remove_senseless_entries(cldf_log)

        tables.apply(remove_inline_markers)

        # filter invalid crossrefs
        entries_by_id = {e['ID']: e for e in tables.entries}

        def valid_crossref(sense, entry_id):
            if entry_id in entries_by_id:
                return True
            else:
                headword = entries_by_id[sense['Entry_ID']]['Headword']
                msg = f'ERROR \\lx {headword}: unresolved cross-reference: {entry_id}'
                print(msg, file=sys.stderr)
                return False

        for sense in tables.senses:
            for field in REF_FIELDS:
                if (refs := sense.get(field)):
                    sense[field] = [r for r in refs if valid_crossref(sense, r)]

        sources = parse_string(self.raw_dir.read('sources.bib'), 'bibtex')
        args.writer.cldf.add_sources(sources)
        self.add_properties(args.writer.cldf)

        args.writer.objects['LanguageTable'] = [self.md.language_row()]
        tables.write(args.writer)
