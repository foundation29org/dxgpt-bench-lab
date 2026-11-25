"""Persistent cache of Text Analytics for Health codes, keyed by the exact DDX text sent to Azure.

Azure bills every record sent to TA4H ($20 per 1,000 on the Standard tier), and the eval pipelines label
the same DDX names again and again (same cases, many models, reruns). In Oct-Nov 2026, 56 % of the records
sent had already been labeled in an earlier run.

- Only successful responses are stored (an empty code list from a successful call is stored too).
- TA4H_CACHE_PATH overrides the file; TA4H_CACHE=off disables the cache.
- Delete the file to relabel from scratch.
- Seed it from labeled outputs already on disk:
  python utils/ta4h_cache.py seed bench
"""

import glob
import json
import logging
import os
import sys
import time
from datetime import date
from typing import Dict, Iterable, List, Optional

EVAL_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
DEFAULT_PATH = os.path.join(EVAL_ROOT, 'bench', 'pipelines', 'ta4h_codes_cache.json')
CODE_TYPES = ('icd10', 'snomed', 'omim', 'orpha')
STALE_LOCK_SECONDS = 600

Codes = Dict[str, List[str]]


class TA4HCodeCache:
    def __init__(self, path: Optional[str] = None, language: str = 'en', model_version: str = 'latest',
                 logger: Optional[logging.Logger] = None):
        self.enabled = os.getenv('TA4H_CACHE', 'on').strip().lower() not in ('off', '0', 'false', 'no')
        self.path = path or os.getenv('TA4H_CACHE_PATH') or DEFAULT_PATH
        self.language = language
        self.model_version = model_version
        self.logger = logger
        self.entries: Dict[str, Dict] = (self._read() or {}) if self.enabled else {}
        self._pending: Dict[str, Dict] = {}

    def _log(self, level: str, msg: str) -> None:
        if self.logger:
            getattr(self.logger, level)(msg)
        if level != 'info':
            print(f"⚠️  {msg}")

    def _read(self) -> Optional[Dict[str, Dict]]:
        """Entries on disk; None if the file exists but cannot be used."""
        if not os.path.exists(self.path):
            return {}
        try:
            with open(self.path, 'r', encoding='utf-8') as f:
                stored = json.load(f)
        except (OSError, ValueError) as e:
            self._log('warning', f"TA4H cache unreadable, not used: {self.path} ({e})")
            return None
        if (stored.get('language'), stored.get('model_version')) != (self.language, self.model_version):
            self._log('warning', f"TA4H cache {self.path} is for {stored.get('language')}/{stored.get('model_version')}, "
                                 f"not {self.language}/{self.model_version}; not used")
            return None
        return stored.get('entries', {})

    def __len__(self) -> int:
        return len(self.entries)

    def get(self, text: str) -> Optional[Codes]:
        entry = self.entries.get(text)
        if entry is None:
            return None
        return {t: list(entry['codes'].get(t, [])) for t in CODE_TYPES}

    def put(self, text: str, codes: Codes) -> None:
        if not self.enabled:
            return
        entry = {'codes': {t: list(codes.get(t, [])) for t in CODE_TYPES}, 'date': date.today().isoformat()}
        self.entries[text] = entry
        self._pending[text] = entry

    def save(self) -> None:
        """Merge new entries into the file under a lock; never raises, a failed save only loses reuse."""
        if not self.enabled or not self._pending:
            return
        lock_path = self.path + '.lock'
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            for _ in range(120):
                try:
                    os.close(os.open(lock_path, os.O_CREAT | os.O_EXCL))
                    break
                except FileExistsError:
                    try:
                        if time.time() - os.path.getmtime(lock_path) > STALE_LOCK_SECONDS:
                            os.remove(lock_path)
                            continue
                    except OSError:
                        pass
                    time.sleep(0.5)
            else:
                self._log('warning', f"TA4H cache locked, {len(self._pending)} new entries not saved: {lock_path}")
                return
            try:
                on_disk = self._read()
                if on_disk is None:
                    if os.path.exists(self.path):
                        os.replace(self.path, self.path + '.unusable')
                    on_disk = {}
                on_disk.update(self._pending)
                temp_path = self.path + '.tmp'
                with open(temp_path, 'w', encoding='utf-8') as f:
                    json.dump({'language': self.language, 'model_version': self.model_version, 'entries': on_disk},
                              f, ensure_ascii=False, sort_keys=True)
                os.replace(temp_path, self.path)
                self._pending = {}
            finally:
                os.remove(lock_path)
        except OSError as e:
            self._log('warning', f"TA4H cache not saved: {e}")


def _labeler_log_is_clean(labeled_path: str) -> bool:
    """True when the run's medlabeler.log exists, shows successful documents and no Azure error."""
    log_path = os.path.join(os.path.dirname(labeled_path), 'medlabeler.log')
    try:
        with open(log_path, 'r', encoding='utf-8', errors='ignore') as f:
            text = f.read()
    except OSError:
        return False
    return 'Azure processing successful' in text and 'AZURE_ERROR' not in text and 'AZURE_API_FAILURE' not in text


def seed_from_labeled_files(paths: Iterable[str], cache: TA4HCodeCache) -> int:
    """Add DDX codes from *___ddxs_from_labeler.json files. An Azure error also produced empty codes, so empty
    entries are taken only from runs whose medlabeler.log shows no error. Texts already cached are kept."""
    added = 0
    files = sorted(paths, key=os.path.getmtime, reverse=True)  # newest file first, so it wins
    for path in files:
        try:
            with open(path, 'r', encoding='utf-8') as f:
                cases = json.load(f)
        except (OSError, ValueError):
            continue
        trust_empty = _labeler_log_is_clean(path)
        for case in cases if isinstance(cases, list) else []:
            for text, info in (case.get('ddx_details') or {}).items():
                codes = (info or {}).get('medical_codes') if isinstance(info, dict) else None
                if text in cache.entries or not isinstance(codes, dict):
                    continue
                if not trust_empty and not any(codes.get(t) for t in CODE_TYPES):
                    continue
                cache.put(text, codes)
                added += 1
    return added


if __name__ == '__main__':
    if len(sys.argv) < 3 or sys.argv[1] != 'seed':
        sys.exit('usage: python utils/ta4h_cache.py seed <folder> [<folder> ...]')
    cache = TA4HCodeCache()
    if not cache.enabled:
        sys.exit('TA4H_CACHE is off')
    found = [p for folder in sys.argv[2:] for p in glob.glob(os.path.join(folder, '**', '*___ddxs_from_labeler.json'), recursive=True)]
    added = seed_from_labeled_files(found, cache)
    cache.save()
    print(f"{len(found)} labeled files, {added} new DDX texts; cache now has {len(cache)} entries: {cache.path}")
