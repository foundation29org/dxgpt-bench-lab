"""Offline tests for the TA4H code cache and its use in the pipeline_v5 labeler (no Azure calls).

Run from the eval root:  py -m unittest utils.__testing__.test_utils.test_ta4h_cache.test_ta4h_cache -v
"""

import json
import os
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest import mock

EVAL_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', '..', '..'))
sys.path.insert(0, EVAL_ROOT)
sys.path.insert(0, os.path.join(EVAL_ROOT, 'bench', 'pipelines', 'pipeline_v5', 'main'))
os.environ.setdefault('AZURE_LANGUAGE_ENDPOINT', 'https://example.invalid/')
os.environ.setdefault('AZURE_LANGUAGE_KEY', 'test-key')

from utils.ta4h_cache import TA4HCodeCache, seed_from_labeled_files  # noqa: E402
import medlabeler  # noqa: E402


class FakeClient:
    """Stands in for TextAnalyticsClient. 'ERR…' texts fail per document; a 'BOOM' batch raises."""

    def __init__(self, *args, **kwargs):
        self.sent = []

    def begin_analyze_healthcare_entities(self, documents, language, model_version):
        self.sent.extend(documents)
        if 'BOOM' in documents:
            raise RuntimeError('service unavailable')
        results = []
        for text in documents:
            if text.startswith('ERR'):
                results.append(SimpleNamespace(is_error=True, error='bad document'))
            elif text.startswith('NONE'):
                results.append(SimpleNamespace(is_error=False, entities=[]))
            else:
                source = SimpleNamespace(name='ICD10CM', entity_id=f'X-{text}')
                entity = SimpleNamespace(text=text, category='Diagnosis', confidence_score=0.9, data_sources=[source])
                results.append(SimpleNamespace(is_error=False, entities=[entity]))
        return SimpleNamespace(result=lambda: results)


def dataset(*names):
    return [{'id': 'c1', 'ddx_details': {n: {'rank': i} for i, n in enumerate(names)}}]


class LabelerCacheTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, 'ta4h.json')
        self.env = mock.patch.dict(os.environ, {'TA4H_CACHE_PATH': self.path, 'TA4H_CACHE': 'on'})
        self.env.start()
        self.client = mock.patch.object(medlabeler, 'TextAnalyticsClient', FakeClient)
        self.client.start()

    def tearDown(self):
        self.client.stop()
        self.env.stop()
        self.tmp.cleanup()

    def run_labeler(self, *names):
        labeler = medlabeler.MedicalLabeler()
        out = labeler.process_dataset(dataset(*names))
        return labeler.client.sent, out[0]['ddx_details']

    def test_second_run_only_sends_new_texts(self):
        sent, ddx = self.run_labeler('Asthma', 'Gout', 'ERR flaky', 'NONE vague')
        self.assertEqual(sorted(sent), ['Asthma', 'ERR flaky', 'Gout', 'NONE vague'])
        self.assertEqual(ddx['Asthma']['medical_codes']['icd10'], ['X-Asthma'])
        sent, ddx = self.run_labeler('Asthma', 'Gout', 'ERR flaky', 'NONE vague', 'Lupus')
        # Failed texts are retried; successful empty results and coded results are reused
        self.assertEqual(sorted(sent), ['ERR flaky', 'Lupus'])
        self.assertEqual(ddx['Gout']['medical_codes']['icd10'], ['X-Gout'])
        self.assertEqual(ddx['NONE vague']['medical_codes'], {'icd10': [], 'snomed': [], 'omim': [], 'orpha': []})
        self.assertEqual(ddx['Lupus']['rank'], 4)

    def test_exception_is_not_cached(self):
        self.run_labeler('BOOM', 'Asthma')  # same batch: the whole call fails
        self.assertFalse(os.path.exists(self.path))
        sent, ddx = self.run_labeler('Asthma')
        self.assertEqual(sent, ['Asthma'])
        self.assertEqual(ddx['Asthma']['medical_codes']['icd10'], ['X-Asthma'])

    def test_cache_off_sends_everything_and_writes_nothing(self):
        with mock.patch.dict(os.environ, {'TA4H_CACHE': 'off'}):
            self.run_labeler('Asthma')
            sent, _ = self.run_labeler('Asthma')
        self.assertEqual(sent, ['Asthma'])
        self.assertFalse(os.path.exists(self.path))

    def test_cached_codes_are_copies(self):
        _, ddx = self.run_labeler('Asthma')
        ddx['Asthma']['medical_codes']['icd10'].append('MUTATED')
        _, ddx = self.run_labeler('Asthma')
        self.assertEqual(ddx['Asthma']['medical_codes']['icd10'], ['X-Asthma'])


class CacheFileTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, 'sub', 'ta4h.json')
        self.codes = {'icd10': ['A'], 'snomed': [], 'omim': [], 'orpha': []}

    def tearDown(self):
        self.tmp.cleanup()

    def test_two_writers_merge(self):
        a, b = TA4HCodeCache(self.path), TA4HCodeCache(self.path)
        a.put('one', self.codes)
        b.put('two', self.codes)
        a.save()
        b.save()
        self.assertEqual(sorted(TA4HCodeCache(self.path).entries), ['one', 'two'])
        self.assertFalse(os.path.exists(self.path + '.lock'))

    def test_stale_lock_is_cleared(self):
        os.makedirs(os.path.dirname(self.path))
        open(self.path + '.lock', 'w').close()
        old = time.time() - 3600
        os.utime(self.path + '.lock', (old, old))
        c = TA4HCodeCache(self.path)
        c.put('one', self.codes)
        c.save()
        self.assertIn('one', TA4HCodeCache(self.path).entries)

    def test_unreadable_file_is_set_aside(self):
        os.makedirs(os.path.dirname(self.path))
        with open(self.path, 'w') as f:
            f.write('{not json')
        c = TA4HCodeCache(self.path)
        self.assertEqual(len(c), 0)
        c.put('one', self.codes)
        c.save()
        self.assertTrue(os.path.exists(self.path + '.unusable'))
        self.assertIn('one', TA4HCodeCache(self.path).entries)

    def test_seed_skips_empty_codes_and_keeps_existing(self):
        c = TA4HCodeCache(self.path)
        c.put('kept', {'icd10': ['OLD']})
        labeled = os.path.join(self.tmp.name, 'run___ddxs_from_labeler.json')
        with open(labeled, 'w', encoding='utf-8') as f:
            json.dump([{'ddx_details': {
                'kept': {'medical_codes': {'icd10': ['NEW']}},
                'coded': {'medical_codes': {'snomed': ['123']}},
                'empty': {'medical_codes': {'icd10': [], 'snomed': [], 'omim': [], 'orpha': []}},
                'no codes key': {'rank': 1}}}], f)
        self.assertEqual(seed_from_labeled_files([labeled], c), 1)
        self.assertEqual(c.get('kept')['icd10'], ['OLD'])
        self.assertEqual(c.get('coded')['snomed'], ['123'])
        self.assertIsNone(c.get('empty'))
        # With a clean labeler log next to the file, empty results are trusted too
        with open(os.path.join(self.tmp.name, 'medlabeler.log'), 'w', encoding='utf-8') as f:
            f.write('INFO Azure processing successful for text ...\n')
        self.assertEqual(seed_from_labeled_files([labeled], c), 1)
        self.assertEqual(c.get('empty')['icd10'], [])
        # A log with an Azure error is not trusted
        c2 = TA4HCodeCache(self.path + '2')
        with open(os.path.join(self.tmp.name, 'medlabeler.log'), 'a', encoding='utf-8') as f:
            f.write('ERROR AZURE_ERROR: Azure Text Analytics error for text: empty...\n')
        seed_from_labeled_files([labeled], c2)
        self.assertIsNone(c2.get('empty'))


if __name__ == '__main__':
    unittest.main()
