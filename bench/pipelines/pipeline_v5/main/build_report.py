#!/usr/bin/env python3
"""
Build docs/benchmark-report-v5.html from the Pipeline V5 run outputs
====================================================================

Reads the latest V5 run of each reference model on narrative_v2, the medium
reasoning-effort runs, the agentic PoC arms (bench/agentic_poc), the HPO v2
runs, the V4 strict HPO runs they are compared with, the model cutoffs and the
PubMed dates of the live block, and writes a self-contained HTML report with
the same stylesheet as the strict reports (docs/benchmark-report-strict.css).

Every number in the report comes from the run files, so after re-scoring
(narrative_v2 v0.2, a new model) it is enough to run this script again.

Usage:
    py build_report.py [--output ../../../../docs/benchmark-report-v5.html]
"""

import argparse
import collections
import glob
import html
import json
import math
import os
import re
import statistics
from datetime import date
from math import comb

import yaml

import compare_judges
from score_blocks import load_details, strict_position

HERE = os.path.dirname(os.path.abspath(__file__))
EVAL_ROOT = os.path.abspath(os.path.join(HERE, '..', '..', '..', '..'))
OUTPUT_ROOT = os.path.join(HERE, 'output')
NARRATIVE_DIR = os.path.join(OUTPUT_ROOT, 'narrative_v2', 'juanjo_classic_v2')
# The published v0.1 sections read the v0.1 copy; the v0.2 section reads the current dataset
NARRATIVE_V2 = os.path.join(EVAL_ROOT, 'bench', 'datasets', 'narrative_v2.v0.1.json')
NARRATIVE_V2_CURRENT = os.path.join(EVAL_ROOT, 'bench', 'datasets', 'narrative_v2.json')
NARRATIVE_TOOLS = os.path.join(EVAL_ROOT, 'data29', 'data-repos', 'narrative-v2')
JUDGE_AUDIT = os.path.join(EVAL_ROOT, 'bench', 'multimodal_beta', 'outputs', 'judge_audit')
BASELINE = 'terra56'
# Cheaper judges re-scored on the same narrative_v2 lists (OUTPUT_TAG judge_<model>)
# claude-opus-5-5: judge from another family (Anthropic), to check the dependence on Gemini
JUDGE_CANDIDATES = ['gemini-3.8-flash', 'gemini-2.5-flash', 'claude-opus-5-5']

# id, run folder, model as in model_cutoffs.yaml, label, colour (fixed per model)
MODELS = [
    ('sol61', 'gpt_6_1_sol_low_translated_en', 'gpt-6.1-sol', 'gpt-6.1-sol low', '#2a78d6'),
    ('opus5', 'claude_opus_5_low_translated_en', 'claude-opus-5', 'Claude Opus 5 low', '#eb6834'),
    ('terra56', 'gpt_5_6_terra_low_translated_en', 'gpt-5.6-terra', 'gpt-5.6-terra low', '#1baf7a'),
    ('terra61', 'gpt_6_1_terra_low_translated_en', 'gpt-6.1-terra', 'gpt-6.1-terra low', '#eda100'),
    ('gem31', 'gemini_3_1_pro_preview_low_translated_en', 'gemini-3.1-pro-preview', 'gemini-3.1-pro-preview low', '#e87ba4'),
    ('mini54', 'gpt_5_4_mini_low_translated_en', 'gpt-5.4-mini', 'gpt-5.4-mini low', '#008300'),
]

GROUPS = [
    ('total', 'Total', lambda c: True),
    ('realRare', 'Raras, casos reales', lambda c: c['metadata']['block'] in ('live', 'urg') and c['metadata'].get('rare_disease') is True),
    ('realCommon', 'No raras, casos reales', lambda c: c['metadata']['block'] in ('live', 'urg') and c['metadata'].get('rare_disease') is False),
    ('realcases', '<code>live</code>+<code>urg</code>', lambda c: c['metadata']['block'] in ('live', 'urg')),
    ('live', '<code>live</code>', lambda c: c['metadata']['block'] == 'live'),
    ('urg', '<code>urg</code>', lambda c: c['metadata']['block'] == 'urg'),
    ('exam', '<code>exam</code>', lambda c: c['metadata']['block'] == 'exam'),
    ('synth', '<code>synth</code>', lambda c: c['metadata']['block'] == 'synth'),
    ('rare', 'Raras', lambda c: c['metadata'].get('rare_disease') is True),
    ('common', 'No raras', lambda c: c['metadata'].get('rare_disease') is False),
]

# Groups for the effort and agentic sections: real cases split by rare / not rare
REAL_SPLIT = [
    ('realcases', 'Casos reales (<code>live</code>+<code>urg</code>)', lambda c: c['metadata']['block'] in ('live', 'urg')),
    ('realRare', 'Raras, casos reales', lambda c: c['metadata']['block'] in ('live', 'urg') and c['metadata'].get('rare_disease') is True),
    ('realCommon', 'No raras, casos reales', lambda c: c['metadata']['block'] in ('live', 'urg') and c['metadata'].get('rare_disease') is False),
    ('exam', '<code>exam</code>', lambda c: c['metadata']['block'] == 'exam'),
    ('total', 'Total', lambda c: True),
]

# Generation prices, USD per million tokens in / out (Server/services/costUtils.js)
PRICES = {'gpt-5.6-terra': (2.0, 12.0), 'gpt-6.1-sol': (2.0, 10.0)}

# Same model and prompt with reasoning_effort medium: model id, run folder
EFFORT = [
    ('terra56', 'gpt_5_6_terra_medium_translated_en'),
    ('sol61', 'gpt_6_1_sol_medium_translated_en'),
]

# Second run of the same model, config and cases (run-to-run variability): model id, run folder
# Same model with the prompt that asks for exactly 5 diagnoses (production left «N» to the model until 30-oct-2026)
N5_PROMPT = 'juanjo_classic_v2_n5'
# MedReaMM pilot250 with text and images through the local Server (V4 strict evaluator, gemini-2.5-pro judge):
# Sol and Terra on the v0.00196 build (prompt «5») on 3-nov, Terra «N» of 24-sep, and Astra on the nested 100 of 8-sep
MEDREAMM_DIR = os.path.join(EVAL_ROOT, 'bench', 'multimodal_beta', 'outputs')
MEDREAMM = [('sol5', 'pilot250_gpt61sol_TI_n5', 'gpt-6.1-sol «5»'), ('terra5', 'pilot250_gpt56terra_TI_n5', 'Terra 5.6 «5»'),
            ('terraN', 'pilot250_gpt56terra_TI_phrase', 'Terra 5.6 «N» (24-sep)')]
MEDREAMM_ASTRA = 'pilot100_gpt6astra_TI'
N5 = [('terra56', 'gpt_5_6_terra_low_translated_en'), ('sol61', 'gpt_6_1_sol_low_translated_en')]
RERUNS = [('terra56', 'gpt_5_6_terra_low_translated_en__rerun2'), ('sol61', 'gpt_6_1_sol_low_translated_en__rerun2')]

# gpt-6.1-sol on HPO v2, same prompt and parameters as Terra's July lists; Flash re-scoring tag
HPO_FOLDERS = {'terra': 'gpt_5_6_terra_low', 'sol': 'gpt_6_1_sol_low'}
FLASH_TAG = '__judge_gemini_3_8_flash'

# MyGene2 gold where the two judges disagree the most: OMIM 108145 is distal arthrogryposis
# type 5 (PIEZO2, same disease); type 5D is another disease (ECEL1, OMIM 615065)
JUDGE_EXAMPLE = ('mygene2_hpo', 'Arthrogryposis with oculomotor limitation and electroretinal anomalies')
# HPO v2 gold plus the MONDO exact synonyms of each OMIM code in accepted_names
# (data29/data-repos/hpo-v2/gold_synonyms.py): same lists and judges, only the gold changes
SYN_VERSION = 'v2_syn'
# sermas (rare-disease DxGPT on App Service): DxGPT's prompt plus «specialized in rare diseases»,
# on four HPO v2 datasets; both prompts graded by Gemini 3.8 Flash
SERMAS_PROMPT = 'sermas_rare'
# Same narrative_v2 lists graded with graded_v3 (Julián's point 6) and one grade per repeated option
GRADED_V3_TAG = '__graded_v3'
GRADED_V3_EXAMPLE = ('L-PMC13354413', 'terra56')
# Same lists scored against the narrative_v2 v0.2 gold (David's validation, 4-nov-2026), graded_v3
V02_TAGS = {'flash': '__v0_2_judge_gemini_3_8_flash_graded_v3', 'pro': '__v0_2_judge_gemini_2_5_pro_graded_v3',
            'opus': '__v0_2_judge_claude_opus_5_5_graded_v3'}
V02_JUDGES = {'flash': 'Gemini 3.8 Flash', 'pro': 'Gemini 2.5 Pro', 'opus': 'Claude Opus 5.5'}
# Official narrative_v2 v0.2 baseline (4-nov-2026): new lists with the «5» prompt on the final texts, Flash with graded_v3.
# Generation prices that are on file: Server/services/costUtils.js and Anthropic's list price for Opus 5.
BASELINE_TAG = '__v0_2'
# 17 more models on the same baseline (11-nov-2026, for /aboutus): same cases, prompt «5», translation, judge and
# shared grade cache (config_<model>_n5_narrative_v2_v0_2.yaml). Claude and grok through the Anthropic and xAI APIs.
EXTRA_BASELINE = [
    ('fable52', 'claude_fable_5_2_low_translated_en', 'claude-fable-5-2', 'Claude Fable 5.2 low', '#b91c1c'),
    ('opus55', 'claude_opus_5_5_low_translated_en', 'claude-opus-5-5', 'Claude Opus 5.5 low', '#ef4444'),
    ('sonnet55', 'claude_sonnet_5_5_low_translated_en', 'claude-sonnet-5-5', 'Claude Sonnet 5.5 low', '#fb923c'),
    ('sol61med', 'gpt_6_1_sol_medium_translated_en', 'gpt-6.1-sol', 'gpt-6.1-sol medium', '#475569'),
    ('terra56med', 'gpt_5_6_terra_medium_translated_en', 'gpt-5.6-terra', 'gpt-5.6-terra medium', '#10b981'),
    ('terra56high', 'gpt_5_6_terra_high_translated_en', 'gpt-5.6-terra', 'gpt-5.6-terra high', '#6ee7b7'),
    ('gpt54', 'gpt_5_4_low_translated_en', 'gpt-5.4', 'gpt-5.4 low', '#2563eb'),
    ('luna', 'gpt_5_6_luna_low_translated_en', 'gpt-5.6-luna', 'gpt-5.6-luna low', '#f59e0b'),
    ('gpt4o', 'gpt_4o_low_translated_en', 'gpt-4o', 'gpt-4o', '#94a3b8'),
    ('o3', 'o3_dxgpt_high_translated_en', 'o3-dxgpt', 'o3 high', '#64748b'),
    ('gem4carbon', 'gemini_4_carbon_low_translated_en', 'gemini-4-carbon', 'gemini-4-carbon low', '#1d4ed8'),
    ('gem4argon', 'gemini_4_argon_low_translated_en', 'gemini-4-argon', 'gemini-4-argon low', '#3b82f6'),
    ('gem38flash', 'gemini_3_8_flash_low_translated_en', 'gemini-3.8-flash', 'gemini-3.8-flash low', '#0891b2'),
    ('gem35flash', 'gemini_3_5_flash_low_translated_en', 'gemini-3.5-flash', 'gemini-3.5-flash low', '#06b6d4'),
    ('gem31lite', 'gemini_3_1_flash_lite_low_translated_en', 'gemini-3.1-flash-lite', 'gemini-3.1-flash-lite low', '#67e8f9'),
    ('grok47', 'grok_4_7_low_translated_en', 'grok-4.7', 'grok-4.7 low', '#7c3aed'),
    ('grok46', 'grok_4_6_low_translated_en', 'grok-4.6', 'grok-4.6 low', '#a78bfa'),
    ('astra63', 'gpt_6_3_astra_low_translated_en', 'gpt-6.3-astra', 'gpt-6.3-astra low', '#c026d3'),
    ('sol62', 'gpt_6_2_sol_low_translated_en', 'gpt-6.2-sol', 'gpt-6.2-sol low', '#4f46e5'),
    ('opus56', 'claude_opus_5_6_low_translated_en', 'claude-opus-5-6', 'Claude Opus 5.6 low', '#db2777'),
]
# When each extra model joined the table: the 17 of 11-nov, and the three candidates of December
EXTRA_ADDED = {'astra63': '17-dic', 'sol62': '17-dic', 'opus56': '22-dic'}
# List prices per 1M tokens (input, output), checked on 11-nov-2026 on the Anthropic, OpenAI, Google and xAI pricing
# pages; gpt-5.6-terra and gpt-6.1-sol as in Server/services/costUtils.js. Gemini 4 doubles from 1-dec-2026 and
# gemini-3.8-flash from 1-jan-2027. gemini-3.5-flash has no published price.
LIST_PRICES = {'claude-fable-5-2': (8.0, 40.0), 'claude-opus-5-5': (4.0, 20.0), 'claude-sonnet-5-5': (2.0, 10.0),
               'claude-opus-5': (5.0, 25.0), 'gpt-6.1-sol': (2.0, 10.0), 'gpt-5.6-terra': (2.0, 12.0),
               'gpt-6.1-terra': (1.0, 5.0), 'gpt-5.4-mini': (0.75, 4.5), 'gpt-5.4': (2.5, 15.0), 'gpt-5.6-luna': (0.2, 1.2),
               'gpt-4o': (2.5, 10.0), 'o3-dxgpt': (2.0, 8.0), 'gemini-4-carbon': (2.0, 10.0), 'gemini-4-argon': (2.0, 10.0),
               'gemini-3.8-flash': (0.75, 3.75), 'gemini-3.1-flash-lite': (0.25, 1.5), 'gemini-3.1-pro-preview': (2.0, 12.0),
               'grok-4.7': (2.0, 6.0), 'grok-4.6': (2.0, 6.0),
               # GlobalStandard on Azure, from Microsoft's announcements (not yet in the retail prices API on 17-dec-2026)
               'gpt-6.3-astra': (8.0, 40.0), 'gpt-6.2-sol': (2.0, 10.0),
               # Anthropic's announcement, 22-dec-2026 (same price as Opus 5.5)
               'claude-opus-5-6': (4.0, 20.0)}
# Mean tokens per case for the models whose emulator.log has no token counts (Gemini, grok): 20 live cases, same prompt
TOKEN_SAMPLE = os.path.join(OUTPUT_ROOT, 'narrative_v2', 'token_sample_2026-11-11.json')
# MedReaMM pilot250 T+I re-scored with the V5 evaluator (11-nov-2026): same lists as MEDREAMM sol5 / terra5
MEDREAMM_V5_DIR = os.path.join(OUTPUT_ROOT, 'medreamm_pilot250_ti', 'juanjo_classic_v2_n5')
MEDREAMM_V5 = {'sol5': 'gpt_6_1_sol_low__server_v0_00196', 'terra5': 'gpt_5_6_terra_low__server_v0_00196'}
# Modo avanzado (12-nov-2026): los mismos 250 casos por el Server local como la web, primero Sol y
# después /diagnose con advanced (Claude Fable 5.2). medreamm_advanced_to_v5.py hace los dos brazos.
MEDREAMM_ADV = {'fable_adv': 'claude_fable_5_2_low__server_v0_00200_advanced', 'sol_adv': 'gpt_6_1_sol_low__server_v0_00200_advanced'}
MEDREAMM_ADV_RUN = 'pilot250_fable52_advanced_TI_n5'
# Coste real de la pasada, sumado de los registros de coste del Server local (logs del 12-nov)
MEDREAMM_ADV_COST = {'fable_adv': (25.706, 246), 'sol_adv': (5.064, 249)}
# gpt-6.3-astra en lugar de Fable en el modo avanzado (17-dic-2026): mismo flujo con una copia temporal de develop
# (v0.00207); coste real sumado del uso que devolvió Azure en cada llamada (8 / 40 $ Astra, 2 / 10 $ Sol por millón)
MEDREAMM_ASTRA_ADV = {'astra_adv': 'gpt_6_3_astra_low__server_v0_00207_astra63_advanced',
                      'sol_astra': 'gpt_6_1_sol_low__server_v0_00207_astra63_advanced'}
MEDREAMM_ASTRA_ADV_RUN = 'pilot250_astra63_advanced_TI_n5'
MEDREAMM_ASTRA_ADV_COST = {'astra_adv': (14.53, 249), 'sol_astra': (4.32, 252)}
# Claude Opus 5.6 en lugar de Fable en el modo avanzado (23-dic-2026): mismo flujo con una copia temporal de develop
# (v0.00209) y el despliegue claude-opus-5-6 de dxgptbot; coste del uso de cada llamada (4 / 20 $ Opus, 2 / 10 $ Sol)
MEDREAMM_OPUS_ADV = {'opus_adv': 'claude_opus_5_6_low__server_v0_00209_opus56_advanced',
                     'sol_opus': 'gpt_6_1_sol_low__server_v0_00209_opus56_advanced'}
MEDREAMM_OPUS_ADV_RUN = 'pilot250_opus56_advanced_TI_n5'
MEDREAMM_OPUS_ADV_COST = {'opus_adv': (15.51, 251), 'sol_opus': (4.30, 251)}
# HPO v3 (10-nov-2026): same Terra and Sol lists, Gemini 3.8 Flash with graded_v3
HPO_V3_TAG = '__judge_gemini_3_8_flash'
# Claude Fable 5.2 low on the four smaller HPO v3 datasets (13-nov-2026): full run with the same
# prompt as the Sol and Terra lists and the same judge as their v3 scoring (Flash, graded_v3)
FABLE_HPO_FOLDER = 'claude_fable_5_2_low'
FABLE_HPO = ['lirical_hpo', 'mygene2_hpo', 'hms_hpo', 'mme_hpo']
FABLE_PRICE = (8.0, 40.0)
# gpt-6.2-sol low on the same four HPO v3 datasets (17-dec-2026), against the gpt-6.1-sol lists of the v3 scoring
SOL62_HPO_FOLDER = 'gpt_6_2_sol_low'
# Production gpt-6.1-sol diagnose calls, 30 days to 17-dec-2026 (Mongo costtracking, ai_call stage, code prices 2 / 10 $):
# calls, cost in USD, mean input and output tokens, mean seconds per call
PROD_SOL_30D = {'calls': 65871, 'cost': 626.52, 'input': 816, 'output': 788, 'seconds': 15.4}
BASELINE_PRICES = {'gpt-6.1-sol': (2.0, 10.0), 'gpt-5.6-terra': (2.0, 12.0), 'gpt-5.4-mini': (0.75, 4.5), 'claude-opus-5': (5.0, 25.0)}
# Same lists graded with graded_v3 by Gemini 3.8 Flash: the bridge before Google retires 2.5 Pro on 1-dec-2026
FLASH_V3_TAG = '__judge_gemini_3_8_flash_graded_v3'
# Claude Opus 5 on the four smaller HPO v2 datasets, same prompt and judge (Gemini 2.5 Pro) as Sol and Terra
OPUS_HPO_FOLDER = 'claude_opus_5_low'
OPUS_HPO = ['lirical_hpo', 'mygene2_hpo', 'hms_hpo', 'mme_hpo']
OPUS_PRICE = (5.0, 25.0)
SERMAS_HPO = ['mme_hpo', 'hms_hpo', 'mygene2_hpo', 'lirical_hpo']
HPO_MODEL_IDS = {'terra': 'gpt-5.6-terra', 'sol': 'gpt-6.1-sol'}

# HPO v2 cases (DDD comes from the public G2P panel) that show what "with gene" and
# "without gene" mean: dataset, case id, why it counts or not
GENE_EXAMPLES = [
    ('ddd_hpo', 'DDD_G2P01077', 'Más de diez genes dan el mismo síndrome de Noonan: sin estudio genético se llega al síndrome, no al gen.'),
    ('ddd_hpo', 'DDD_G2P00906', 'Más de veinte genes dan la misma anemia de Fanconi.'),
    ('ddd_hpo', 'DDD_G2P00034', 'El síndrome de Rett se debe casi siempre a MECP2: el modelo nombra el gen y cuenta en las dos.'),
    ('ddd_hpo', 'DDD_G2P01363', 'Sin el gen queda «autism», un rasgo y no un diagnóstico: no se añade nombre sin gen.'),
    ('ddd_hpo', 'DDD_G2P00001', 'Respuesta de otra enfermedad: no cuenta en ninguna.'),
]

# Agentic PoC arms: base model id, arm, label, models whose lists must exist
# before the second stage (the panel waits for the slowest)
POC_WORK = os.path.join(EVAL_ROOT, 'bench', 'agentic_poc', 'work')
POC_ARMS = [
    ('terra56', 'arm_a_self_critique', 'A · autocrítica', ['terra56']),
    ('terra56', 'arm_c_sources', 'C · fuentes HPO + PubMed', ['terra56']),
    ('terra56', 'arm_b_panel_terra_sol', 'B2 · panel Terra + Sol', ['terra56', 'sol61']),
    ('terra56', 'arm_b_panel', 'B · panel Terra + Sol + Opus', ['terra56', 'sol61', 'opus5']),
    ('sol61', 'arm_a_self_critique_on_sol', 'A · autocrítica', ['sol61']),
    ('sol61', 'arm_c_sources_on_sol', 'C · fuentes HPO + PubMed', ['sol61']),
    ('sol61', 'arm_b_panel_terra_sol_on_sol', 'B2 · panel Terra + Sol, modera Sol', ['sol61', 'terra56']),
]

# HPO datasets: key, label, V4 strict folder under judge_audit
HPO = [
    ('ddd_hpo', 'DDD', os.path.join('rare_hpo_terra_strict_gemini25pro', 'ddd')),
    ('ramedis_hpo', 'RAMEDIS', os.path.join('rare_hpo_terra_strict_gemini25pro', 'ramedis')),
    ('lirical_hpo', 'LIRICAL', os.path.join('rare_hpo_terra_strict_gemini25pro', 'lirical')),
    ('mygene2_hpo', 'MyGene2', os.path.join('rare_hpo_terra_strict_gemini25pro', 'mygene2')),
    ('hms_hpo', 'HMS', 'hms88_gpt56terra_low_strict'),
    ('mme_hpo', 'MME', os.path.join('rare_hpo_terra_strict_gemini25pro', 'mme')),
]

# all_256_clean, Terra low: V4 strict and the first V5 re-evaluation (pipeline_v5/main/README.md)
ALL256 = [
    ('gpt-5.6-terra low', 'V4 strict', 63.3, 80.1, 83.2),
    ('gpt-5.6-terra low', 'V5 <code>graded_v1</code>, gold del dataset (sin normalizar)', 69.1, 79.3, 81.2),
    ('gpt-6.1-terra low', 'V4 strict', 62.5, 75.0, 77.3),
    ('gpt-6.1-sol low', 'V4 strict', 64.1, 76.6, 82.0),
]


def position(resolution):
    return int(resolution['position'][1:]) if resolution else None


def latest_run(folder):
    runs = sorted(glob.glob(os.path.join(folder, '2*')))
    return runs[-1] if runs else None


def metrics(strict, lax=None):
    n = len(strict)
    lax = strict if lax is None else lax

    def pct(values, k):
        return round(100 * sum(1 for p in values if p is not None and p <= k) / n, 1) if n else None

    matched = [p for p in strict if p is not None]
    return {
        'n': n, 'r1': pct(strict, 1), 'r3': pct(strict, 3), 'r5': pct(strict, 5),
        'cov': round(100 * len(matched) / n, 1) if n else None,
        'avgPos': round(statistics.mean(matched), 3) if matched else None,
        'p1': sum(1 for p in strict if p == 1), 'p23': sum(1 for p in strict if p in (2, 3)),
        'p45': sum(1 for p in strict if p in (4, 5)), 'p6p': sum(1 for p in strict if p is not None and p >= 6),
        'laxR1': pct(lax, 1), 'laxR5': pct(lax, 5),
    }


def mcnemar_p(wins, losses):
    n = wins + losses
    if n == 0:
        return 1.0
    return min(1.0, 2 * sum(comb(n, i) for i in range(min(wins, losses) + 1)) / 2 ** n)


def paired(a, b, ids, k):
    """Cases where a hits and b misses (wins) and the reverse, with exact McNemar.
    k is a cutoff, or a dict with a cutoff per case."""
    def hit(positions, i):
        cutoff = k[i] if isinstance(k, dict) else k
        return positions[i] is not None and positions[i] <= cutoff
    wins = sum(1 for i in ids if hit(a, i) and not hit(b, i))
    losses = sum(1 for i in ids if hit(b, i) and not hit(a, i))
    return {'wins': wins, 'losses': losses, 'net': round(100 * (wins - losses) / len(ids), 1),
            'p': round(mcnemar_p(wins, losses), 3)}


def pooled_sign_test(a_runs, b_runs, ids, k=1):
    """Both runs of each model at once: per case, hits of A minus hits of B (each from 0 to the number of runs),
    and an exact two-sided sign test on the cases where they differ."""
    def hits(runs, i):
        return sum(1 for p in runs if p[i] is not None and p[i] <= k)
    diffs = [hits(a_runs, i) - hits(b_runs, i) for i in ids]
    wins, losses = sum(1 for d in diffs if d > 0), sum(1 for d in diffs if d < 0)
    n = wins + losses
    p = min(1.0, 2 * sum(math.comb(n, j) for j in range(min(wins, losses) + 1)) / 2 ** n) if n else 1.0
    return {'a': round(100 * sum(hits(a_runs, i) for i in ids) / (len(a_runs) * len(ids)), 1),
            'b': round(100 * sum(hits(b_runs, i) for i in ids) / (len(b_runs) * len(ids)), 1),
            'wins': wins, 'losses': losses, 'p': p}


def finished_run(folder):
    """Latest run in folder whose evaluation has finished (summary.json written), or None."""
    runs = [r for r in sorted(glob.glob(os.path.join(folder, '2*'))) if os.path.exists(os.path.join(r, 'summary.json'))]
    return runs[-1] if runs else None


def load_labeled(folder):
    with open(glob.glob(os.path.join(folder, '*___ddxs_from_labeler.json'))[0], 'r', encoding='utf-8') as f:
        return json.load(f)


def narrative_run(folder):
    """Strict positions of the latest V5 run in a narrative_v2 folder, the run name and the labeler lists."""
    run = latest_run(os.path.join(NARRATIVE_DIR, folder))
    details = load_details(os.path.join(run, 'evaluation_details.txt'))
    strict = {k: position(v['eval_details']['final_resolution']) for k, v in details.items()}
    return strict, os.path.basename(run), load_labeled(os.path.join(NARRATIVE_DIR, folder))


def hpo_example(case):
    """Gold with gene, gene-free name, and the model's answer graded against each: the first
    option that hits either gold, or the first option if none does."""
    roles = {g['name']: (g.get('details') or {}).get('role') for g in case['gdx_details']}
    gold = next(name for name, role in roles.items() if role != 'clinical')
    clinical = next((name for name, role in roles.items() if role == 'clinical'), None)
    grades = {t['gdx']: [o['grade'] for o in t['options']] for t in case['eval_details'].get('graded_trace', [])}
    names = [d['name'] for d in case['ddx_details']]
    hits = [p for p in range(len(names)) if grades[gold][p] == 2 or (clinical and grades[clinical][p] == 2)]
    p = hits[0] if hits else 0
    return {'gold': gold, 'clinical': clinical, 'answer': names[p], 'position': p + 1,
            'gradeGold': grades[gold][p], 'gradeClinical': grades[clinical][p] if clinical else None}


def generation_cost(folder, model):
    """Mean generation cost per case in USD, from the token counts in emulator.log."""
    log = os.path.join(NARRATIVE_DIR, folder, 'emulator.log')
    if model not in PRICES or not os.path.exists(log):
        return None
    with open(log, 'r', encoding='utf-8', errors='ignore') as f:
        tokens = [(int(a), int(b)) for a, b in re.findall(r'prompt=(\d+), completion=(\d+)', f.read())]
    price_in, price_out = PRICES[model]
    return sum(a * price_in + b * price_out for a, b in tokens) / 1e6 / len(tokens) if tokens else None


def hpo_sol():
    """gpt-6.1-sol against Terra on the HPO v2 datasets Sol has finished, with Gemini 2.5 Pro,
    and how Gemini 3.8 Flash grades the same lists. Case ids are prefixed with the dataset."""
    result = {'rows': [], 'pending': [], 'judges': []}
    every = {name: {} for name in ('terra', 'sol', 'terraGene', 'solGene')}
    limit, cost, judge_cost, times = {}, 0.0, 0.0, []
    flash_parts = {'terra': [], 'sol': []}
    flash_pos = {(m, j): {} for m in HPO_FOLDERS for j in ('pro', 'flash')}
    example = {(j, kind): [0, 0] for j in ('pro', 'flash') for kind in ('da5', 'da5d')}
    example['cases'] = set()
    for key, label, _ in HPO:
        folder = os.path.join(OUTPUT_ROOT, f'{key}_v2', 'juanjo_classic_v2')
        runs = {m: finished_run(os.path.join(folder, f)) for m, f in HPO_FOLDERS.items()}
        for m, f in HPO_FOLDERS.items():
            flash = finished_run(os.path.join(folder, f + FLASH_TAG))
            if runs[m] and flash:
                pro_details = load_details(os.path.join(runs[m], 'evaluation_details.txt'))
                flash_details = load_details(os.path.join(flash, 'evaluation_details.txt'))
                common = [i for i in pro_details if i in flash_details]
                flash_parts[m].append(compare_judges.agreement(pro_details, flash_details, common))
                for judge, details in (('pro', pro_details), ('flash', flash_details)):
                    flash_pos[(m, judge)].update({f'{key}:{i}': strict_position(details[i], False) for i in common})
                    if key == JUDGE_EXAMPLE[0]:
                        count_example(details, judge, example)
        if not runs['sol']:
            result['pending'].append(label)
            continue
        details = {m: load_details(os.path.join(runs[m], 'evaluation_details.txt')) for m in HPO_FOLDERS}
        lengths = {m: {c['id']: len(c.get('ddx_details', {})) for c in load_labeled(os.path.join(folder, f))}
                   for m, f in HPO_FOLDERS.items()}
        ids = [i for i in details['terra'] if i in details['sol']]
        keys = [f'{key}:{i}' for i in ids]
        for m in HPO_FOLDERS:
            every[m].update({f'{key}:{i}': strict_position(details[m][i], False) for i in ids})
            every[m + 'Gene'].update({f'{key}:{i}': strict_position(details[m][i], True) for i in ids})
        limit.update({f'{key}:{i}': min(5, lengths['terra'][i]) for i in ids})
        sol_folder = os.path.join(folder, HPO_FOLDERS['sol'])
        cost += (generation_cost(sol_folder, 'gpt-6.1-sol') or 0) * len(lengths['sol'])
        times += [c['emulator_time_seconds'] for c in load_labeled(sol_folder) if c.get('emulator_time_seconds')]
        with open(os.path.join(runs['sol'], 'summary.json'), 'r', encoding='utf-8') as f:
            judge_cost += json.load(f)['judge']['estimated_cost_usd']
        result['rows'].append(sol_row(label, keys, every, limit, lengths, ids))
    if result['rows']:
        keys = list(every['terra'])
        result['total'] = sol_row('Total', keys, every, limit, None, None)
        result['cost'] = cost / len(keys)
        result['latency'] = round(statistics.median(times), 1)
        result['judgeCost'] = round(judge_cost, 2)
    for m, parts in flash_parts.items():
        if parts:
            keys = list(flash_pos[(m, 'pro')])
            result['judges'].append({'model': m, **compare_judges.summarize(parts),
                                     'proR1': metrics([flash_pos[(m, 'pro')][k] for k in keys])['r1'],
                                     'flashR1': metrics([flash_pos[(m, 'flash')][k] for k in keys])['r1']})
    keys = [k for k in flash_pos[('sol', 'flash')] if k in flash_pos[('terra', 'flash')]]
    if keys:
        result['flash'] = {'n': len(keys), 'r1': paired(flash_pos[('sol', 'flash')], flash_pos[('terra', 'flash')], keys, 1),
                           **{m: metrics([flash_pos[(m, 'flash')][k] for k in keys]) for m in HPO_FOLDERS}}
        mygene = [k for k in keys if k.startswith(JUDGE_EXAMPLE[0] + ':')]
        cases = example.pop('cases')
        result['example'] = {'grades': {f'{j}_{kind}': v for (j, kind), v in example.items()}, 'cases': len(cases),
                             'solR1': {j: metrics([flash_pos[('sol', j)][k] for k in mygene])['r1'] for j in ('pro', 'flash')}}
    return result


def hpo_syn():
    """Same HPO lists and judges, gold v2 against gold v2 plus MONDO exact synonyms (HPO v2_syn)."""
    result = {'rows': [], 'agreement': [], 'example': {}}
    positions = {}
    for judge, tag in (('pro', ''), ('flash', FLASH_TAG)):
        for m, f in HPO_FOLDERS.items():
            before, after, labels = {}, {}, []
            for key, label, _ in HPO:
                runs = [finished_run(os.path.join(OUTPUT_ROOT, f'{key}_{version}', 'juanjo_classic_v2', f + tag))
                        for version in ('v2', SYN_VERSION)]
                if not all(runs):
                    continue
                details = [load_details(os.path.join(run, 'evaluation_details.txt')) for run in runs]
                for i in details[0]:
                    if i in details[1]:
                        before[f'{key}:{i}'] = strict_position(details[0][i], False)
                        after[f'{key}:{i}'] = strict_position(details[1][i], False)
                labels.append(label)
                if key == JUDGE_EXAMPLE[0] and judge == 'pro':
                    for name, d in zip(('v2', 'syn'), details):
                        counts = result['example'].setdefault(name, {(name, kind): [0, 0] for kind in ('da5', 'da5d')} | {'cases': set()})
                        count_example(d, name, counts)
            positions[(judge, m)] = (before, after)
            if before:
                keys = list(before)
                result['rows'].append({'judge': judge, 'model': m, 'datasets': labels, 'n': len(keys),
                                       'before': metrics([before[k] for k in keys]), 'after': metrics([after[k] for k in keys]),
                                       'test': paired(after, before, keys, 1)})
    for m in HPO_FOLDERS:
        if (('pro', m) not in positions) or (('flash', m) not in positions):
            continue
        keys = [k for k in positions[('pro', m)][0] if k in positions[('flash', m)][0]]
        if not keys:
            continue
        row = {'model': m, 'n': len(keys)}
        for index, version in enumerate(('v2', 'syn')):
            pro, flash = positions[('pro', m)][index], positions[('flash', m)][index]
            row[version] = {'sameP1': round(100 * sum(1 for k in keys if (pro[k] == 1) == (flash[k] == 1)) / len(keys), 1),
                            'pro': metrics([pro[k] for k in keys])['r1'], 'flash': metrics([flash[k] for k in keys])['r1']}
        result['agreement'].append(row)
    result['example'] = {version: {kind: counts[(version, kind)] for kind in ('da5', 'da5d')}
                         for version, counts in result['example'].items()}
    return result


def lax_position(case):
    """Best position with grade 1 or 2 for any gold: a near miss counts."""
    best = strict_position(case, False)
    for trace in case['eval_details'].get('graded_trace', []):
        for option in trace['options']:
            if option['grade'] in (1, 2):
                best = option['position'] if best is None else min(best, option['position'])
    return best


def hpo_opus():
    """Claude Opus 5 against Sol and Terra on the HPO v2 datasets Opus has finished, Gemini 2.5 Pro judge."""
    folders = {**HPO_FOLDERS, 'opus': OPUS_HPO_FOLDER}
    strict, lax = {m: {} for m in folders}, {m: {} for m in folders}
    rows, lengths, tokens, judge_cost = [], [], [0, 0], 0.0
    for key, label, _ in HPO:
        if key not in OPUS_HPO:
            continue
        root = os.path.join(OUTPUT_ROOT, f'{key}_v2', 'juanjo_classic_v2')
        runs = {m: finished_run(os.path.join(root, f)) for m, f in folders.items()}
        if not all(runs.values()):
            continue
        details = {m: load_details(os.path.join(r, 'evaluation_details.txt')) for m, r in runs.items()}
        ids = sorted(set.intersection(*(set(d) for d in details.values())))
        keys = [f'{key}:{i}' for i in ids]
        for m in folders:
            strict[m].update({f'{key}:{i}': strict_position(details[m][i], False) for i in ids})
            lax[m].update({f'{key}:{i}': lax_position(details[m][i]) for i in ids})
        rows.append({'label': label, 'n': len(keys), **{m: metrics([strict[m][k] for k in keys]) for m in folders},
                     'r1': paired(strict['sol'], strict['opus'], keys, 1)})
        folder = os.path.join(root, OPUS_HPO_FOLDER)
        lengths += [len(c.get('ddx_details', {})) for c in load_labeled(folder)]
        with open(os.path.join(folder, 'emulator.log'), 'r', encoding='utf-8', errors='ignore') as f:
            for a, b in re.findall(r'input=(\d+), output=(\d+)', f.read()):
                tokens[0] += int(a)
                tokens[1] += int(b)
        with open(os.path.join(runs['opus'], 'summary.json'), 'r', encoding='utf-8') as f:
            judge_cost += json.load(f)['judge']['estimated_cost_usd']
    keys = list(strict['opus'])
    if not keys:
        return None
    total = {'label': 'Total', 'n': len(keys), **{m: metrics([strict[m][k] for k in keys]) for m in folders},
             'r1': paired(strict['sol'], strict['opus'], keys, 1), 'r5': paired(strict['sol'], strict['opus'], keys, 5),
             'terraR1': paired(strict['terra'], strict['opus'], keys, 1)}
    return {'rows': rows, 'total': total, 'options': statistics.median(lengths),
            'lax': {m: metrics([lax[m][k] for k in keys])['r1'] for m in folders},
            'laxTest': paired(lax['sol'], lax['opus'], keys, 1),
            'cost': (tokens[0] * OPUS_PRICE[0] + tokens[1] * OPUS_PRICE[1]) / 1e6 / len(lengths), 'judgeCost': round(judge_cost, 2)}


def option_key(case_id, gold, name):
    return case_id, gold, re.sub(r'[\W_]+', ' ', name.lower()).strip()


def graded_v3(dataset, tag=GRADED_V3_TAG):
    """graded_v2 against graded_v3 on the same narrative_v2 lists, Gemini 2.5 Pro on both."""
    runs = {}
    for mid, folder, _, name, color in MODELS:
        v3 = finished_run(os.path.join(NARRATIVE_DIR, folder + tag))
        if v3:
            runs[mid] = {'name': name, 'color': color,
                         'v2': load_details(os.path.join(latest_run(os.path.join(NARRATIVE_DIR, folder)), 'evaluation_details.txt')),
                         'v3': load_details(os.path.join(v3, 'evaluation_details.txt')), 'v3Run': v3}
    if not runs:
        return None
    groups = {key: [i for i, c in dataset.items() if belongs(c)] for key, _, belongs in REAL_SPLIT}
    result = {'models': [], 'n': len(runs)}
    positions = {}
    for mid, r in runs.items():
        pos = {v: {i: position(c['eval_details']['final_resolution']) for i, c in r[v].items()} for v in ('v2', 'v3')}
        positions[mid] = pos
        result['models'].append({'id': mid, 'name': r['name'], 'color': r['color'],
                                 'groups': {key: {'n': len(ids), 'v2': metrics([pos['v2'][i] for i in ids]), 'v3': metrics([pos['v3'][i] for i in ids]),
                                                  'r1': paired(pos['v3'], pos['v2'], ids, 1)} for key, ids in groups.items()}})
    result['order'] = {v: [m['name'] for m in sorted(result['models'], key=lambda m: -m['groups']['realcases'][v]['r1'])] for v in ('v2', 'v3')}
    if {'sol61', 'terra56'} <= set(positions):
        result['solTerra'] = {v: {key: paired(positions['sol61'][v], positions['terra56'][v], groups[key], 1) for key in ('realcases', 'realRare')}
                              for v in ('v2', 'v3')}

    # Identical options (same case, gold and text) across the models, and how each option's grade moved
    seen = {v: {} for v in ('v2', 'v3')}
    moves = {}
    for r in runs.values():
        for v in ('v2', 'v3'):
            for case_id, case in r[v].items():
                for trace in case['eval_details'].get('graded_trace', []):
                    for option in trace['options']:
                        if option['grade'] is not None and not option.get('code_match'):
                            seen[v].setdefault(option_key(case_id, trace['gdx'], option['name']), set()).add(option['grade'])
        for case_id, case in r['v2'].items():
            after = {(t['gdx'], o['position']): o['grade'] for t in r['v3'].get(case_id, {}).get('eval_details', {}).get('graded_trace', [])
                     for o in t['options']}
            for trace in case['eval_details'].get('graded_trace', []):
                for option in trace['options']:
                    new = after.get((trace['gdx'], option['position']))
                    if option['grade'] is not None and new is not None:
                        moves[(option['grade'], new)] = moves.get((option['grade'], new), 0) + 1
    # Cases that change their P1 hit, whether the P1 grade came from the cache and whether the option is a disjunction
    p1 = {'gains': 0, 'losses': 0, 'reused': 0, 'disjunction': 0}
    for r in runs.values():
        for case_id, case in r['v2'].items():
            before = position(case['eval_details']['final_resolution']) == 1
            resolution = r['v3'][case_id]['eval_details']['final_resolution']
            after = position(resolution) == 1
            if after and not before:
                p1['gains'] += 1
                option = list(resolution['matched_ddx'])[0]
                p1['disjunction'] += bool(re.search(r'/|\bor\b', option, re.I))
                p1['reused'] += any(o['position'] == 1 and o['grade'] == 2 and o.get('grade_reused')
                                    for t in r['v3'][case_id]['eval_details']['graded_trace'] for o in t['options'])
            p1['losses'] += before and not after
    result['p1'] = p1
    result['consistency'] = {v: {'repeated': sum(1 for s in seen[v].values()), 'differ': sum(1 for s in seen[v].values() if len(s) > 1)}
                             for v in ('v2', 'v3')}
    result['moves'] = {f'{a}{b}': n for (a, b), n in moves.items()}
    case_id, mid = GRADED_V3_EXAMPLE
    if mid in runs and case_id in runs[mid]['v2']:
        result['example'] = {v: [(o['name'], o['grade']) for t in runs[mid][v][case_id]['eval_details']['graded_trace'] for o in t['options']
                                 if o['position'] == 1][0] for v in ('v2', 'v3')}
    cost = {'v3': 0.0, 'calls': 0, 'reused': 0}
    for r in runs.values():
        with open(os.path.join(r['v3Run'], 'summary.json'), 'r', encoding='utf-8') as f:
            judge = json.load(f)['judge']
        cost['v3'] += judge['estimated_cost_usd'] or 0
        cost['calls'] += judge['calls']
        cost['reused'] += judge.get('reused_grades', 0)
    result['cost'] = cost
    return result


def judge_bridge(dataset):
    """Gemini 2.5 Pro against Gemini 3.8 Flash on the same narrative_v2 lists, both with graded_v3."""
    groups = {key: [i for i, c in dataset.items() if belongs(c)] for key, _, belongs in REAL_SPLIT}
    models, parts, positions = [], [], {}
    for mid, folder, _, name, color in MODELS:
        pro, flash = (finished_run(os.path.join(NARRATIVE_DIR, folder + tag)) for tag in (GRADED_V3_TAG, FLASH_V3_TAG))
        if not (pro and flash):
            continue
        details = {j: load_details(os.path.join(r, 'evaluation_details.txt')) for j, r in (('pro', pro), ('flash', flash))}
        common = [i for i in details['pro'] if i in details['flash']]
        parts.append(compare_judges.agreement(details['pro'], details['flash'], common))
        pos = {j: {i: position(details[j][i]['eval_details']['final_resolution']) for i in common} for j in details}
        positions[mid] = pos
        with open(os.path.join(flash, 'summary.json'), 'r', encoding='utf-8') as f:
            cost = json.load(f)['judge']['estimated_cost_usd'] or 0
        models.append({'id': mid, 'name': name, 'color': color, 'cost': cost,
                       'groups': {key: {'n': len(ids), 'pro': metrics([pos['pro'][i] for i in ids]),
                                        'flash': metrics([pos['flash'][i] for i in ids]),
                                        'r1': paired(pos['flash'], pos['pro'], ids, 1)} for key, ids in groups.items()}})
    if not models:
        return None
    order = {j: [m['name'] for m in sorted(models, key=lambda m: -m['groups']['realcases'][j]['r1'])] for j in ('pro', 'flash')}
    result = {'models': models, 'agreement': compare_judges.summarize(parts), 'order': order,
              'tau': compare_judges.kendall_tau(order['pro'], order['flash']), 'cost': sum(m['cost'] for m in models)}
    if {'sol61', 'terra56'} <= set(positions):
        result['solTerra'] = {j: {key: paired(positions['sol61'][j], positions['terra56'][j], groups[key], 1) for key in ('realcases', 'realRare')}
                              for j in ('pro', 'flash')}
    return result


def medreamm_positions(folder):
    path = os.path.join(MEDREAMM_DIR, folder, 'evaluation_v4_primary_strict', 'evaluation_details.txt')
    if not os.path.exists(path):
        return None
    return {i: position(c['eval_details'].get('final_resolution')) for i, c in load_details(path).items()}


def medreamm_advanced(sol_3nov):
    """Fable 5.2 en el modo avanzado (12-nov) frente a Sol de la misma pasada y al del 3-nov, con V5."""
    pos, lax, judge_cost = {}, {}, 0.0
    for key, folder in {**MEDREAMM_ADV, **MEDREAMM_ASTRA_ADV, **MEDREAMM_OPUS_ADV}.items():
        run = finished_run(os.path.join(MEDREAMM_V5_DIR, folder))
        if not run:
            continue
        details = load_details(os.path.join(run, 'evaluation_details.txt'))
        pos[key] = {i: position(c['eval_details'].get('final_resolution')) for i, c in details.items()}
        lax[key] = {i: position(c['eval_details'].get('lax_resolution')) for i, c in details.items()}
        if key in MEDREAMM_ADV:  # the paragraph quotes the judge cost of the Fable pass only
            with open(os.path.join(run, 'summary.json'), 'r', encoding='utf-8') as f:
                judge_cost += json.load(f)['judge'].get('estimated_cost_usd') or 0
    if 'fable_adv' not in pos:
        return None
    responses = os.path.join(MEDREAMM_DIR, MEDREAMM_ADV_RUN, 'responses.jsonl')
    if not os.path.isfile(responses):
        return None
    pos['sol5'] = sol_3nov
    ids = sorted(set.intersection(*(set(p) for p in pos.values())))
    with open(responses, encoding='utf-8') as f:
        rows = [json.loads(line) for line in f if line.strip()]
    adv = sorted(r['advanced']['duration_seconds'] for r in rows if (r.get('advanced') or {}).get('status') == 'success')
    astra_wait = None
    astra_responses = os.path.join(MEDREAMM_DIR, MEDREAMM_ASTRA_ADV_RUN, 'responses.jsonl')
    if 'astra_adv' in pos and os.path.isfile(astra_responses):
        with open(astra_responses, encoding='utf-8') as f:
            waits = sorted(r['advanced']['duration_seconds'] for r in map(json.loads, f)
                           if (r.get('advanced') or {}).get('status') == 'success')
        astra_wait = {'median': statistics.median(waits), 'p95': waits[min(len(waits) - 1, int(0.95 * len(waits)))],
                      'max': waits[-1], 'n': len(waits)}
    opus_wait = None
    opus_responses = os.path.join(MEDREAMM_DIR, MEDREAMM_OPUS_ADV_RUN, 'responses.jsonl')
    if 'opus_adv' in pos and os.path.isfile(opus_responses):
        with open(opus_responses, encoding='utf-8') as f:
            waits = sorted(r['advanced']['duration_seconds'] for r in map(json.loads, f)
                           if (r.get('advanced') or {}).get('status') == 'success')
        opus_wait = {'median': statistics.median(waits), 'p95': waits[min(len(waits) - 1, int(0.95 * len(waits)))],
                     'max': waits[-1], 'n': len(waits)}
    first = sorted(r['duration_seconds'] - ((r.get('advanced') or {}).get('duration_seconds') or 0) for r in rows)
    pct_of = lambda v, p: v[min(len(v) - 1, int(p * len(v)))]
    result = {
        'n': len(ids), 'judgeCost': round(judge_cost, 2),
        **{key: metrics([pos[key][i] for i in ids]) for key in pos},
        'pairs': {f'{a}|{b}': {'r1': paired(pos[a], pos[b], ids, 1), 'r5': paired(pos[a], pos[b], ids, 5)}
                  for a, b in (('fable_adv', 'sol5'), ('fable_adv', 'sol_adv'), ('sol_adv', 'sol5'), ('astra_adv', 'fable_adv'),
                               ('astra_adv', 'sol_astra'), ('sol_astra', 'sol_adv'), ('opus_adv', 'fable_adv'),
                               ('opus_adv', 'sol_opus')) if a in pos and b in pos},
        'lax': {key: metrics([lax[key][i] for i in ids]) for key in lax},
        'wait': {'median': statistics.median(adv), 'p95': pct_of(adv, 0.95), 'max': adv[-1], 'n': len(adv)},
        'firstStep': {'median': statistics.median(first), 'p95': pct_of(first, 0.95)},
        'skipped': sum(1 for r in rows if (r.get('advanced') or {}).get('status') == 'skipped'),
        'anonymized': sum(1 for r in rows if (r.get('advanced') or {}).get('used_anonymized_text')),
        'cost': {key: {'total': total, 'perCase': total / n}
                 for key, (total, n) in {**MEDREAMM_ADV_COST, **MEDREAMM_ASTRA_ADV_COST, **MEDREAMM_OPUS_ADV_COST}.items()},
        'astraWait': astra_wait, 'opusWait': opus_wait,
    }
    return result


def medreamm():
    """Sol against Terra on MedReaMM pilot250 T+I, same Server build and evaluator; Astra on the nested 100."""
    pos, arms = {}, []
    for key, folder, name in MEDREAMM:
        pos[key] = medreamm_positions(folder)
        if pos[key] is None:
            return None
        with open(os.path.join(MEDREAMM_DIR, folder, 'responses.jsonl'), encoding='utf-8') as f:
            times = sorted(r['duration_seconds'] for r in map(json.loads, f) if r.get('status') == 'success')
        arms.append({'key': key, 'name': name, 'latency': round(statistics.median(times), 1),
                     'p95': round(times[int(0.95 * (len(times) - 1))], 1)})
    ids = sorted(set.intersection(*(set(p) for p in pos.values())))
    for a in arms:
        a.update(metrics([pos[a['key']][i] for i in ids]))
    pairs = [{'a': a, 'b': b, 'n': len(ids), 'r1': paired(pos[a], pos[b], ids, 1), 'r5': paired(pos[a], pos[b], ids, 5)}
             for a, b in (('sol5', 'terra5'), ('sol5', 'terraN'), ('terra5', 'terraN'))]
    result = {'n': len(ids), 'arms': arms, 'pairs': pairs}
    # Same Sol and Terra lists with the V5 evaluator (Gemini 3.8 Flash, graded_v3), gold = principal diagnosis as in V4
    v5, judge_cost = {}, 0.0
    for key, folder in MEDREAMM_V5.items():
        run = finished_run(os.path.join(MEDREAMM_V5_DIR, folder))
        if not run:
            v5 = None
            break
        v5[key] = {i: position(c['eval_details'].get('final_resolution'))
                   for i, c in load_details(os.path.join(run, 'evaluation_details.txt')).items()}
        with open(os.path.join(run, 'summary.json'), 'r', encoding='utf-8') as f:
            judge_cost += json.load(f)['judge'].get('estimated_cost_usd') or 0
    if v5:
        result['advanced'] = medreamm_advanced(v5['sol5'])
        ids5 = sorted(set(v5['sol5']) & set(v5['terra5']))
        result['v5'] = {'n': len(ids5), 'judgeCost': round(judge_cost, 2),
                        **{key: metrics([v5[key][i] for i in ids5]) for key in v5},
                        'r1': paired(v5['sol5'], v5['terra5'], ids5, 1), 'r5': paired(v5['sol5'], v5['terra5'], ids5, 5),
                        'vsV4': {key: paired(v5[key], pos[key], [i for i in ids5 if i in pos[key]], 1) for key in v5}}
    astra = medreamm_positions(MEDREAMM_ASTRA)
    if astra:
        nested = [i for i in ids if i in astra]
        result['nested'] = {'n': len(nested), 'astra': metrics([astra[i] for i in nested]),
                            **{key: metrics([pos[key][i] for i in nested]) for key in ('sol5', 'terra5')},
                            'r1': paired(pos['sol5'], astra, nested, 1), 'r5': paired(pos['sol5'], astra, nested, 5)}
    return result


def narrative_v02():
    """The six models on the validated real cases of narrative_v2 v0.2: same lists, v0.2 gold, graded_v3."""
    if not os.path.exists(NARRATIVE_V2_CURRENT):
        return None
    with open(NARRATIVE_V2_CURRENT, 'r', encoding='utf-8') as f:
        dataset = {c['id']: c for c in json.load(f)}
    validated = [i for i, c in dataset.items() if c['metadata'].get('validation', {}).get('status') == 'validated']
    if not validated:
        return None
    with open(os.path.join(NARRATIVE_TOOLS, 'decisions_v0.2.yaml'), 'r', encoding='utf-8') as f:
        decisions = yaml.safe_load(f)['cases']

    def run_positions(folder, tag, root=NARRATIVE_DIR):
        for name in (folder + tag, folder.replace('_low', '') + tag):
            run = finished_run(os.path.join(root, name))
            if run:
                details = load_details(os.path.join(run, 'evaluation_details.txt'))
                with open(os.path.join(run, 'summary.json'), 'r', encoding='utf-8') as f:
                    cost = json.load(f)['judge'].get('estimated_cost_usd') or 0
                return {i: position(c['eval_details'].get('final_resolution')) for i, c in details.items()}, details, cost
        return None, None, 0

    pos, details, cost = {}, {}, collections.Counter()
    for mid, folder, _, name, color in MODELS:
        for judge, tag in {**V02_TAGS, 'v01': FLASH_V3_TAG}.items():
            pos[(mid, judge)], details[(mid, judge)], c = run_positions(folder, tag)
            cost[judge] += c
    if any(p is None for p in pos.values()):
        return None
    # Only the validated cases that already have lists; those from the reserve batch have none yet.
    scored = [i for i in validated if all(i in p for p in pos.values())]
    leak_cut = {i for i in scored if 'leak_removed' in decisions.get(i, {}).get('text', [])}
    groups = {'realcases': scored,
              'realRare': [i for i in scored if dataset[i]['metadata']['rare_disease']],
              'realCommon': [i for i in scored if not dataset[i]['metadata']['rare_disease']],
              'noLeakCut': [i for i in scored if i not in leak_cut]}
    models = []
    for mid, folder, _, name, color in MODELS:
        flash = pos[(mid, 'flash')]
        models.append({'id': mid, 'name': name, 'color': color,
                       'groups': {key: {'n': len(ids), 'v02': metrics([flash[i] for i in ids]),
                                        'v01': metrics([pos[(mid, 'v01')][i] for i in ids]),
                                        'r1': paired(flash, pos[(mid, 'v01')], ids, 1)} for key, ids in groups.items()},
                       'r1ByJudge': {j: metrics([pos[(mid, j)][i] for i in scored])['r1'] for j in V02_TAGS}})
    result = {'n': len(scored), 'validated': len(validated),
              'pending': sum(1 for c in dataset.values() if c['metadata'].get('validation', {}).get('status') == 'pending'),
              'leakCut': len(leak_cut), 'models': models, 'cost': {j: round(cost[j], 2) for j in V02_TAGS},
              'rare': len(groups['realRare']), 'common': len(groups['realCommon'])}
    result['agreement'] = {f'{a}/{b}': compare_judges.summarize([compare_judges.agreement(details[(m['id'], a)], details[(m['id'], b)], scored)
                                                                  for m in models])
                           for a, b in (('flash', 'pro'), ('flash', 'opus'), ('pro', 'opus'))}
    sol, terra = {}, {}
    for mid, folder, store in (('sol61', 'gpt_6_1_sol_low_translated_en', sol), ('terra56', 'gpt_5_6_terra_low_translated_en', terra)):
        store['runs'] = [pos[(mid, 'flash')], run_positions(folder, '__rerun2_' + V02_TAGS['flash'].lstrip('_'))[0]]
        store['n5'] = run_positions(folder, V02_TAGS['flash'], NARRATIVE_DIR + '_n5')[0]
    if all(sol['runs']) and all(terra['runs']):
        result['solTerra'] = {key: pooled_sign_test(sol['runs'], terra['runs'], ids) for key, ids in groups.items()}
    if sol['n5'] and terra['n5']:
        result['solTerraN5'] = {key: {**paired(sol['n5'], terra['n5'], ids, 1), 'a': metrics([sol['n5'][i] for i in ids])['r1'],
                                      'b': metrics([terra['n5'][i] for i in ids])['r1']} for key, ids in groups.items()}
    return result


def baseline_groups():
    """Cases of narrative_v2 v0.2 by group: the validated real cases (all, rare, not rare, live, urg), exam, synth
    and the total. Returns (dataset, status, validated, groups) or None."""
    if not os.path.exists(NARRATIVE_V2_CURRENT):
        return None
    with open(NARRATIVE_V2_CURRENT, 'r', encoding='utf-8') as f:
        dataset = {c['id']: c for c in json.load(f)}
    meta = {i: c['metadata'] for i, c in dataset.items()}
    status = {i: m.get('validation', {}).get('status') for i, m in meta.items()}
    validated = [i for i in dataset if status[i] == 'validated']
    groups = {'realcases': validated,
              'realRare': [i for i in validated if meta[i]['rare_disease']],
              'realCommon': [i for i in validated if not meta[i]['rare_disease']],
              **{block: [i for i in (validated if block in ('live', 'urg') else dataset) if meta[i]['block'] == block]
                 for block in ('live', 'urg', 'exam', 'synth')},
              'total': list(dataset)}
    return dataset, status, validated, groups


def narrative_baseline():
    """The official narrative_v2 v0.2 baseline: six models, new lists with the «5» prompt, Flash with graded_v3."""
    found = baseline_groups()
    if not found:
        return None
    dataset, status, validated, groups = found
    with open(NARRATIVE_V2, 'r', encoding='utf-8') as f:
        v01 = {c['id']: c['case'] for c in json.load(f)}
    # Validated cases whose text is the one the classic lists were made from
    same_text = [i for i in validated if v01.get(i) == dataset[i]['case']]
    root = NARRATIVE_DIR + '_n5'

    def load(folder):
        run = finished_run(os.path.join(root, folder))
        if not run:
            return None
        details = load_details(os.path.join(run, 'evaluation_details.txt'))
        with open(os.path.join(run, 'summary.json'), 'r', encoding='utf-8') as f:
            judge = json.load(f)['judge']
        # Judge cost of every scoring in the folder: the first one and the rescorings after each gold change
        judge_cost = 0
        for evaluation in glob.glob(os.path.join(root, folder, '2*', 'summary.json')):
            with open(evaluation, 'r', encoding='utf-8') as f:
                judge_cost += json.load(f)['judge'].get('estimated_cost_usd') or 0
        return {'run': run, 'judge': judge, 'judgeCost': judge_cost,
                'strict': {i: position(c['eval_details'].get('final_resolution')) for i, c in details.items()},
                'lax': {i: lax_position(c) for i, c in details.items()}}

    runs, models = {}, []
    for mid, folder, model, name, color in MODELS:
        runs[mid] = load(folder + BASELINE_TAG)
        if runs[mid] is None:
            return None
        labeled = load_labeled(os.path.join(root, folder + BASELINE_TAG))
        with open(os.path.join(root, folder + BASELINE_TAG, 'emulator.log'), 'r', encoding='utf-8', errors='ignore') as f:
            tokens = [(int(a), int(b)) for a, b in re.findall(r'(?:prompt|input)=(\d+), (?:completion|output)=(\d+)', f.read())]
        price = BASELINE_PRICES.get(model)
        classic = finished_run(os.path.join(NARRATIVE_DIR, folder + V02_TAGS['flash']))
        classic = {i: position(c['eval_details'].get('final_resolution'))
                   for i, c in load_details(os.path.join(classic, 'evaluation_details.txt')).items()}
        strict, lax = runs[mid]['strict'], runs[mid]['lax']
        models.append({
            'id': mid, 'name': name.replace(' low', ''), 'color': color, 'run': os.path.basename(runs[mid]['run']),
            'groups': {key: metrics([strict[i] for i in ids], [lax[i] for i in ids]) for key, ids in groups.items()},
            'options': statistics.median(len(c.get('ddx_details') or {}) for c in labeled),
            'latency': round(statistics.median(c['emulator_time_seconds'] for c in labeled if c.get('emulator_time_seconds')), 1),
            'genCost': sum(a * price[0] + b * price[1] for a, b in tokens) / 1e6 / len(tokens) if price and tokens else None,
            'judgeCost': runs[mid]['judgeCost'], 'judgeFailed': runs[mid]['judge'].get('failed_calls', 0),
            'prompt': {'n5': metrics([strict[i] for i in same_text])['r1'], 'classic': metrics([classic[i] for i in same_text])['r1'],
                       'test': paired(strict, classic, same_text, 1)}})
    for m in models:
        m['vsTerra'] = paired(runs[m['id']]['strict'], runs[BASELINE]['strict'], validated, 1)
    models.sort(key=lambda m: -m['groups']['realcases']['r1'])
    top_pair = paired(runs[models[0]['id']]['strict'], runs[models[1]['id']]['strict'], validated, 1)
    result = {'models': models, 'n': len(validated), 'rare': len(groups['realRare']), 'common': len(groups['realCommon']),
              'live': len(groups['live']), 'urg': len(groups['urg']), 'total': len(dataset), 'sameText': len(same_text),
              'pending': sum(1 for s in status.values() if s == 'pending'), 'topPair': top_pair}
    reruns = {mid: load(folder + BASELINE_TAG + '_rerun2') for mid, folder, *_ in MODELS if mid in ('sol61', BASELINE)}
    if all(reruns.values()):
        result['solTerra'] = {key: pooled_sign_test([runs['sol61']['strict'], reruns['sol61']['strict']],
                                                    [runs[BASELINE]['strict'], reruns[BASELINE]['strict']], groups[key])
                              for key in ('realcases', 'realRare', 'realCommon', 'live', 'urg')}
        result['rerunR1'] = {mid: metrics([r['strict'][i] for i in validated])['r1'] for mid, r in reruns.items()}
        result['rerunCost'] = sum(r['judgeCost'] for r in reruns.values())
    return result


def baseline_strict(folder):
    """Strict positions, labeler lists and the run's judge summary of a finished narrative_v2 v0.2 run, or None."""
    path = os.path.join(NARRATIVE_DIR + '_n5', folder + BASELINE_TAG)
    run = finished_run(path)
    if not run:
        return None
    details = load_details(os.path.join(run, 'evaluation_details.txt'))
    with open(os.path.join(run, 'summary.json'), 'r', encoding='utf-8') as f:
        judge = json.load(f)['judge']
    return {'run': run, 'path': path, 'judge': judge, 'labeled': load_labeled(path),
            'strict': {i: position(c['eval_details'].get('final_resolution')) for i, c in details.items()}}


def list_cost(path, model):
    """Mean generation cost per case in USD at list price: tokens from emulator.log, or from TOKEN_SAMPLE
    (output plus reasoning) when the log has none. Returns (cost, source) or (None, None)."""
    price = LIST_PRICES.get(model)
    if not price:
        return None, None
    with open(os.path.join(path, 'emulator.log'), 'r', encoding='utf-8', errors='ignore') as f:
        tokens = [(int(a), int(b)) for a, b in re.findall(r'(?:prompt|input)=(\d+), (?:completion|output)=(\d+)', f.read())]
    if tokens:
        return sum(a * price[0] + b * price[1] for a, b in tokens) / 1e6 / len(tokens), 'log'
    if os.path.exists(TOKEN_SAMPLE):
        with open(TOKEN_SAMPLE, 'r', encoding='utf-8') as f:
            sample = json.load(f)['models'].get(model)
        if sample:
            return (sample['input_tokens'] * price[0] + (sample['output_tokens'] + sample['reasoning_tokens']) * price[1]) / 1e6, 'sample'
    return None, None


def narrative_extra():
    """The 17 models added to the v0.2 baseline on 11-nov-2026, and every baseline model against gpt-6.1-sol."""
    found = baseline_groups()
    if not found:
        return None
    _, _, validated, groups = found
    base = {mid: baseline_strict(folder) for mid, folder, *_ in MODELS}
    if not all(base.values()):
        return None
    sol = base['sol61']['strict']
    fable = baseline_strict('claude_fable_5_2_low_translated_en')
    rows, pending = [], []
    for mid, folder, model, name, color in EXTRA_BASELINE:
        r = baseline_strict(folder)
        if not r:
            pending.append(name)
            continue
        cost, source = list_cost(r['path'], model)
        strict = r['strict']
        rows.append({
            'id': mid, 'name': name, 'color': color, 'run': os.path.basename(r['run']),
            'groups': {key: metrics([strict.get(i) for i in ids]) for key, ids in groups.items()},
            'options': statistics.median(len(c.get('ddx_details') or {}) for c in r['labeled']),
            'latency': round(statistics.median(c['emulator_time_seconds'] for c in r['labeled'] if c.get('emulator_time_seconds')), 1),
            'genCost': cost, 'costSource': source,
            'judgeCost': r['judge'].get('estimated_cost_usd') or 0, 'judgeFailed': r['judge'].get('failed_calls', 0),
            'vsSol': paired(strict, sol, validated, 1),
            'vsFable': paired(strict, fable['strict'], validated, 1) if fable and mid != 'fable52' else None,
            'vsFable5': paired(strict, fable['strict'], validated, 5) if fable and mid != 'fable52' else None})
    return {'models': rows, 'pending': pending,
            'baselineVsSol': {mid: paired(b['strict'], sol, validated, 1) for mid, b in base.items() if mid != 'sol61'},
            'baselineCost': {mid: list_cost(base[mid]['path'], model) for mid, _, model, *_ in MODELS}}


def hpo_v3():
    """Terra and Sol on HPO v3 (10-nov-2026): same lists as HPO v2, Gemini 3.8 Flash with graded_v3.
    Strict position with the gold with or without gene, as in the HPO v2 section."""
    rows, every = [], {'terra': {}, 'sol': {}}
    judge_cost = 0.0
    for key, label, _ in HPO:
        folder = os.path.join(OUTPUT_ROOT, f'{key}_v3', 'juanjo_classic_v2')
        runs = {m: finished_run(os.path.join(folder, f + HPO_V3_TAG)) for m, f in HPO_FOLDERS.items()}
        if not all(runs.values()):
            return None
        details = {m: load_details(os.path.join(runs[m], 'evaluation_details.txt')) for m in HPO_FOLDERS}
        for m in HPO_FOLDERS:
            with open(os.path.join(runs[m], 'summary.json'), 'r', encoding='utf-8') as f:
                judge_cost += json.load(f)['judge'].get('estimated_cost_usd') or 0
        ids = [i for i in details['terra'] if i in details['sol']]
        pos = {m: {i: strict_position(details[m][i], False) for i in ids} for m in HPO_FOLDERS}
        for m in HPO_FOLDERS:
            every[m].update({f'{key}:{i}': p for i, p in pos[m].items()})
        rows.append({'label': label, 'n': len(ids), **{m: metrics(list(pos[m].values())) for m in HPO_FOLDERS},
                     'r1': paired(pos['sol'], pos['terra'], ids, 1), 'r5': paired(pos['sol'], pos['terra'], ids, 5)})
    keys = list(every['terra'])
    total = {'label': 'Total', 'n': len(keys), **{m: metrics([every[m][k] for k in keys]) for m in HPO_FOLDERS},
             'r1': paired(every['sol'], every['terra'], keys, 1), 'r5': paired(every['sol'], every['terra'], keys, 5)}
    return {'rows': rows, 'total': total, 'judgeCost': round(judge_cost, 2)}


def hpo_v3_fable():
    """Claude Fable 5.2 low against Sol and Terra on the HPO v3 datasets Fable has run (13-nov-2026).
    Same strict position as hpo_v3, on the cases the three models share."""
    folders = {**HPO_FOLDERS, 'fable': FABLE_HPO_FOLDER}
    labels = {key: label for key, label, _ in HPO}
    strict = {m: {} for m in folders}
    rows, lengths, tokens, judge_cost = [], [], [0, 0], 0.0
    for key in FABLE_HPO:
        root = os.path.join(OUTPUT_ROOT, f'{key}_v3', 'juanjo_classic_v2')
        runs = {m: finished_run(os.path.join(root, f + HPO_V3_TAG)) for m, f in HPO_FOLDERS.items()}
        runs['fable'] = finished_run(os.path.join(root, FABLE_HPO_FOLDER))
        if not all(runs.values()):
            continue
        details = {m: load_details(os.path.join(r, 'evaluation_details.txt')) for m, r in runs.items()}
        ids = sorted(set.intersection(*(set(d) for d in details.values())))
        keys = [f'{key}:{i}' for i in ids]
        for m in folders:
            strict[m].update({f'{key}:{i}': strict_position(details[m][i], False) for i in ids})
        rows.append({'label': labels[key], 'n': len(keys), **{m: metrics([strict[m][k] for k in keys]) for m in folders},
                     'r1': paired(strict['fable'], strict['sol'], keys, 1), 'r5': paired(strict['fable'], strict['sol'], keys, 5)})
        fable_folder = os.path.join(root, FABLE_HPO_FOLDER)
        lengths += [len(c.get('ddx_details', {})) for c in load_labeled(fable_folder)]
        # Generation tokens from the «Claude usage — input=…, output=…» lines of the emulator
        with open(os.path.join(fable_folder, 'emulator.log'), 'r', encoding='utf-8', errors='ignore') as f:
            for a, b in re.findall(r'input=([\d,]+), output=([\d,]+)', f.read()):
                tokens[0] += int(a.replace(',', ''))
                tokens[1] += int(b.replace(',', ''))
        with open(os.path.join(runs['fable'], 'summary.json'), 'r', encoding='utf-8') as f:
            judge_cost += json.load(f)['judge'].get('estimated_cost_usd') or 0
    keys = list(strict['fable'])
    if not keys:
        return None
    total = {'label': 'Total', 'n': len(keys), **{m: metrics([strict[m][k] for k in keys]) for m in folders},
             'r1': paired(strict['fable'], strict['sol'], keys, 1), 'r5': paired(strict['fable'], strict['sol'], keys, 5),
             'terraR1': paired(strict['fable'], strict['terra'], keys, 1), 'terraR5': paired(strict['fable'], strict['terra'], keys, 5)}
    cost = (tokens[0] * FABLE_PRICE[0] + tokens[1] * FABLE_PRICE[1]) / 1e6
    return {'rows': rows, 'total': total, 'options': statistics.median(lengths), 'cost': round(cost, 2),
            'perCase': cost / len(lengths), 'judgeCost': round(judge_cost, 2)}


def sol62_vs_sol61():
    """gpt-6.2-sol low against gpt-6.1-sol low on the four HPO v3 datasets Fable ran, same prompt and judge."""
    labels = {key: label for key, label, _ in HPO}
    rows, every = [], {'sol': {}, 'sol62': {}}
    for key in FABLE_HPO:
        root = os.path.join(OUTPUT_ROOT, f'{key}_v3', 'juanjo_classic_v2')
        runs = {'sol': finished_run(os.path.join(root, HPO_FOLDERS['sol'] + HPO_V3_TAG)),
                'sol62': finished_run(os.path.join(root, SOL62_HPO_FOLDER))}
        if not all(runs.values()):
            return None
        details = {m: load_details(os.path.join(r, 'evaluation_details.txt')) for m, r in runs.items()}
        ids = sorted(set(details['sol']) & set(details['sol62']))
        pos = {m: {i: strict_position(details[m][i], False) for i in ids} for m in runs}
        for m in runs:
            every[m].update({f'{key}:{i}': v for i, v in pos[m].items()})
        rows.append({'label': labels[key], 'n': len(ids), **{m: metrics(list(pos[m].values())) for m in runs},
                     'r1': paired(pos['sol62'], pos['sol'], ids, 1), 'r5': paired(pos['sol62'], pos['sol'], ids, 5)})
    keys = list(every['sol'])
    total = {'label': 'Total', 'n': len(keys), **{m: metrics([every[m][k] for k in keys]) for m in every},
             'r1': paired(every['sol62'], every['sol'], keys, 1), 'r5': paired(every['sol62'], every['sol'], keys, 5)}
    return {'rows': rows, 'total': total}


def hpo_sermas():
    """Sol and Terra with the sermas prompt against juanjo_classic_v2 on the same HPO v2 cases, Flash judge on both."""
    prompts = ('juanjo_classic_v2', SERMAS_PROMPT)
    pos = {(m, p): {} for m in HPO_FOLDERS for p in prompts}
    labels, lists, ds_keys = [], {m: {'lengths': [], 'times': [], 'cost': 0.0} for m in HPO_FOLDERS}, {}
    for key, label, _ in HPO:
        if key not in SERMAS_HPO:
            continue
        root = os.path.join(OUTPUT_ROOT, f'{key}_v2')
        runs = {(m, p): finished_run(os.path.join(root, p, f + FLASH_TAG)) for m, f in HPO_FOLDERS.items() for p in prompts}
        if not all(runs.values()):
            continue
        details = {k: load_details(os.path.join(r, 'evaluation_details.txt')) for k, r in runs.items()}
        ids = sorted(set.intersection(*(set(d) for d in details.values())))
        for k in runs:
            pos[k].update({f'{key}:{i}': strict_position(details[k][i], False) for i in ids})
        labels.append(label)
        ds_keys[label] = [f'{key}:{i}' for i in ids]
        for m, f in HPO_FOLDERS.items():
            path = os.path.join(root, SERMAS_PROMPT, f + FLASH_TAG)
            labeled = load_labeled(path)
            lists[m]['lengths'] += [len(c.get('ddx_details', {})) for c in labeled]
            lists[m]['times'] += [c['emulator_time_seconds'] for c in labeled if c.get('emulator_time_seconds')]
            lists[m]['cost'] += (generation_cost(path, HPO_MODEL_IDS[m]) or 0) * len(labeled)
    keys = list(pos[('sol', SERMAS_PROMPT)])
    if not keys:
        return None
    return {
        'datasets': labels, 'n': len(keys),
        'prompt': {m: {'classic': metrics([pos[(m, prompts[0])][k] for k in keys]), 'sermas': metrics([pos[(m, prompts[1])][k] for k in keys]),
                       'r1': paired(pos[(m, prompts[1])], pos[(m, prompts[0])], keys, 1),
                       'r5': paired(pos[(m, prompts[1])], pos[(m, prompts[0])], keys, 5)} for m in HPO_FOLDERS},
        'solTerra': {p: {'r1': paired(pos[('sol', p)], pos[('terra', p)], keys, 1), 'r5': paired(pos[('sol', p)], pos[('terra', p)], keys, 5)}
                     for p in prompts},
        'rows': [{'label': label, 'n': len(ks),
                  **{name: {m: metrics([pos[(m, p)][k] for k in ks]) for m in HPO_FOLDERS} for name, p in (('classic', prompts[0]), ('sermas', prompts[1]))},
                  **{f'{name}R{k}': paired(pos[('sol', p)], pos[('terra', p)], ks, k) for name, p in (('classic', prompts[0]), ('sermas', prompts[1]))
                     for k in (1, 5)}}
                 for label, ks in list(ds_keys.items()) + [('Total', keys)]],
        'lists': {m: {'options': statistics.median(v['lengths']), 'under5': round(100 * sum(1 for n in v['lengths'] if n < 5) / len(v['lengths'])),
                      'latency': round(statistics.median(v['times']), 1), 'cost': v['cost'] / len(v['lengths'])} for m, v in lists.items()},
    }


def count_example(details, judge, counts):
    """Grade 2 out of all grades the judge gave to «type 5» and «type 5D» options for the example gold."""
    for case_id, case in details.items():
        for trace in case['eval_details'].get('graded_trace', []):
            if trace['gdx'] != JUDGE_EXAMPLE[1]:
                continue
            counts['cases'].add(case_id)
            for option in trace['options']:
                name = option['name'].lower()
                kind = 'da5d' if re.search(r'type 5d|\b5d\b', name) else 'da5' if re.search(r'type 5\b|\bda5\b', name) else None
                if kind and option['grade'] is not None:
                    counts[(judge, kind)][0] += option['grade'] == 2
                    counts[(judge, kind)][1] += 1


def sol_row(label, keys, every, limit, lengths, ids):
    row = {'label': label, 'n': len(keys),
           **{m: metrics([every[m][k] for k in keys]) for m in every},
           'r1': paired(every['sol'], every['terra'], keys, 1), 'r5': paired(every['sol'], every['terra'], keys, 5),
           'length': paired(every['sol'], every['terra'], keys, limit),
           'lengthHit': {m: round(100 * sum(1 for k in keys if every[m][k] is not None and every[m][k] <= limit[k]) / len(keys), 1)
                         for m in HPO_FOLDERS}}
    if lengths:
        row['options'] = {m: statistics.median(lengths[m][i] for i in ids) for m in HPO_FOLDERS}
    return row


def collect():
    with open(NARRATIVE_V2, 'r', encoding='utf-8') as f:
        dataset = {c['id']: c for c in json.load(f)}
    with open(os.path.join(NARRATIVE_TOOLS, 'work', 'live_dates.json'), 'r', encoding='utf-8') as f:
        live_dates = json.load(f)
    with open(os.path.join(NARRATIVE_TOOLS, 'model_cutoffs.yaml'), 'r', encoding='utf-8') as f:
        cutoffs = yaml.safe_load(f)['models']

    data = {'models': [], 'mcnemar': {}, 'cutoffs': [], 'liveMonths': {}, 'hpo': [], 'geneExamples': []}
    positions = {}
    for mid, folder, model, label, color in MODELS:
        run = latest_run(os.path.join(NARRATIVE_DIR, folder))
        details = load_details(os.path.join(run, 'evaluation_details.txt'))
        with open(os.path.join(run, 'summary.json'), 'r', encoding='utf-8') as f:
            summary = json.load(f)
        with open(glob.glob(os.path.join(NARRATIVE_DIR, folder, '*___ddxs_from_labeler.json'))[0], 'r', encoding='utf-8') as f:
            labeled = json.load(f)
        strict = {k: position(v['eval_details']['final_resolution']) for k, v in details.items()}
        lax = {k: position(v['eval_details']['lax_resolution']) for k, v in details.items()}
        positions[mid] = strict
        groups = {}
        for key, _, belongs in GROUPS:
            ids = [i for i, c in dataset.items() if belongs(c)]
            groups[key] = metrics([strict[i] for i in ids], [lax[i] for i in ids])
        unseen = [i for i, row in live_dates.items() if model not in row['maybe_seen_by']]
        groups['liveUnseen'] = metrics([strict[i] for i in unseen], [lax[i] for i in unseen])
        times = [c['emulator_time_seconds'] for c in labeled if c.get('emulator_time_seconds')]
        data['models'].append({
            'id': mid, 'name': label, 'model': model, 'color': color, 'run': os.path.basename(run),
            'latency': round(statistics.median(times), 1), 'genCost': generation_cost(folder, model),
            'options': statistics.median(len(c.get('ddx_details', {})) for c in labeled),
            'judgeCalls': summary['judge']['calls'], 'judgeCost': summary['judge']['estimated_cost_usd'],
            'judgeErrors': len(summary['global']['cases_with_judge_errors']),
            'judge': summary['configuration'].get('judge_model'),
            'judgePrompt': summary['configuration'].get('judge_prompt_version', 'graded_v2'),
            'cutoff': str(cutoffs.get(model, {}).get('cutoff', '')), 'groups': groups,
        })

    for subset in ('realRare', 'realCommon', 'realcases', 'total'):
        belongs = dict((k, f) for k, _, f in GROUPS)[subset]
        ids = [i for i, c in dataset.items() if belongs(c)]
        for k in (1, 5):
            rows = [{'id': mid, **paired(positions[mid], positions[BASELINE], ids, k)} for mid, *_ in MODELS if mid != BASELINE]
            data['mcnemar'][f'{subset}_r{k}'] = {'n': len(ids), 'rows': rows}

    split_ids = {key: [i for i, c in dataset.items() if belongs(c)] for key, _, belongs in REAL_SPLIT}
    by_id = {m['id']: m for m in data['models']}
    data['effort'] = []
    for mid, folder in EFFORT:
        if not latest_run(os.path.join(NARRATIVE_DIR, folder)):
            continue
        low = by_id[mid]
        medium, run, labeled = narrative_run(folder)
        times = [c['emulator_time_seconds'] for c in labeled if c.get('emulator_time_seconds')]
        data['effort'].append({
            'id': mid, 'name': low['model'], 'color': low['color'], 'run': run,
            'low': {'latency': low['latency'], 'genCost': low['genCost'], 'options': low['options']},
            'medium': {'latency': round(statistics.median(times), 1), 'genCost': generation_cost(folder, low['model']),
                       'options': statistics.median(len(c.get('ddx_details', {})) for c in labeled)},
            'groups': {key: {'n': len(ids), 'low': metrics([positions[mid][i] for i in ids]),
                             'medium': metrics([medium[i] for i in ids]),
                             'r1': paired(medium, positions[mid], ids, 1), 'r5': paired(medium, positions[mid], ids, 5)}
                       for key, ids in split_ids.items()},
        })

    # Exactly 5 diagnoses against «N»: same model, cases and judge, only the prompt changes
    data['n5'] = []
    for mid, folder in N5:
        path = os.path.join(OUTPUT_ROOT, 'narrative_v2', N5_PROMPT, folder)
        run = finished_run(path)
        if not run:
            continue
        details = load_details(os.path.join(run, 'evaluation_details.txt'))
        five = {i: strict_position(c, False) for i, c in details.items()}
        labeled = load_labeled(path)
        lengths = [len(c.get('ddx_details', {})) for c in labeled]
        base = by_id[mid]
        data['n5'].append({
            'name': base['model'], 'color': base['color'],
            'n': {'options': base['options'], 'latency': base['latency'], 'cost': base['genCost'],
                  'under5': round(100 * sum(1 for c in narrative_run(folder)[2] if len(c.get('ddx_details', {})) < 5) / 300)},
            'five': {'options': statistics.median(lengths), 'cost': generation_cost(path, base['model']),
                     'latency': round(statistics.median(c['emulator_time_seconds'] for c in labeled if c.get('emulator_time_seconds')), 1),
                     'under5': round(100 * sum(1 for n in lengths if n < 5) / len(lengths))},
            'groups': {key: {'n': len(ids), 'base': metrics([positions[mid][i] for i in ids]), 'five': metrics([five[i] for i in ids]),
                             'r1': paired(five, positions[mid], ids, 1), 'r5': paired(five, positions[mid], ids, 5)}
                       for key, ids in split_ids.items()},
        })

    data['medreamm'] = medreamm()
    if data['medreamm']:
        data['medreamm']['colors'] = {'sol5': model_color(data, 'sol61'), 'terra5': model_color(data, 'terra56')}

    # Same model run twice: how many cases flip by chance, and whether the Sol gap holds in every pairing of runs
    data['rerun'] = None
    runs = {}
    for mid, folder in RERUNS:
        if finished_run(os.path.join(NARRATIVE_DIR, folder)):
            runs[mid] = [positions[mid], narrative_run(folder)[0]]
    if runs:
        data['rerun'] = {'models': [{'id': mid, 'name': by_id[mid]['model'], 'groups': {key: {
            'n': len(ids), 'first': metrics([first[i] for i in ids]), 'second': metrics([second[i] for i in ids]),
            'change': paired(second, first, ids, 1), 'change5': paired(second, first, ids, 5),
        } for key, ids in split_ids.items()}} for mid, (first, second) in runs.items()], 'cross': []}
        sol_runs = runs.get('sol61', [positions['sol61']])
        terra_runs = runs.get(BASELINE, [positions[BASELINE]])
        if len(sol_runs) == len(terra_runs) == 2:
            data['rerun']['pooled'] = {key: pooled_sign_test(sol_runs, terra_runs, ids) for key, ids in split_ids.items()}
        for si, sol in enumerate(sol_runs, 1):
            for ti, terra in enumerate(terra_runs, 1):
                data['rerun']['cross'].append({'sol': si, 'terra': ti, 'groups': {
                    key: {'sol': metrics([sol[i] for i in ids])['r1'], 'terra': metrics([terra[i] for i in ids])['r1'],
                          'test': paired(sol, terra, ids, 1)} for key, ids in split_ids.items()}})

    # Agentic PoC: each arm against the model whose list it revised. R@5 can rise
    # only because an arm returns more options, so the length control counts a
    # hit only within the number of options the base gave in that case.
    real = split_ids['realcases']
    folders = {mid: folder for mid, folder, *_ in MODELS}
    base_length = {mid: {c['id']: min(5, len(c.get('ddx_details', {}))) for c in narrative_run(folders[mid])[2]}
                   for mid in dict.fromkeys(a[0] for a in POC_ARMS)}
    data['poc'] = {'bases': {}, 'arms': []}
    for mid in base_length:
        m = by_id[mid]
        data['poc']['bases'][mid] = {
            'name': m['model'], 'color': m['color'], 'cost': m['genCost'], 'latency': m['latency'], 'options': m['options'],
            'groups': {key: metrics([positions[mid][i] for i in ids]) for key, ids in split_ids.items()},
            'lengthHit': round(100 * sum(1 for i in real if positions[mid][i] is not None and positions[mid][i] <= base_length[mid][i]) / len(real), 1),
        }
    for base, arm, label, members in POC_ARMS:
        folder = f'{folders[base]}__{arm}'
        traces_path = os.path.join(POC_WORK, f'{arm}_traces.json')
        if not latest_run(os.path.join(NARRATIVE_DIR, folder)):
            continue
        arm_positions, run, labeled = narrative_run(folder)
        row = {
            'base': base, 'arm': arm, 'label': label, 'run': run,
            'options': statistics.median(len(c.get('ddx_details', {})) for c in labeled),
            'groups': {key: metrics([arm_positions[i] for i in ids]) for key, ids in split_ids.items()},
            'vsBase': {f'r{k}': paired(arm_positions, positions[base], real, k) for k in (1, 5)},
            'vsBaseRare': paired(arm_positions, positions[base], split_ids['realRare'], 1),
            'vsBaseCommon': paired(arm_positions, positions[base], split_ids['realCommon'], 1),
            'vsSol': paired(arm_positions, positions['sol61'], real, 1),
            'length': paired(arm_positions, positions[base], real, base_length[base]),
            'lengthHit': round(100 * sum(1 for i in real if arm_positions[i] is not None and arm_positions[i] <= base_length[base][i]) / len(real), 1),
            'stageCost': None, 'cost': None, 'latency': None,
        }
        if os.path.exists(traces_path):
            with open(traces_path, 'r', encoding='utf-8') as f:
                traces = json.load(f)
            totals, n = traces['totals'], len(traces['cases'])
            row['stageCost'] = totals['cost_usd'] / n
            row['stageCalls'] = totals['calls'] / n
            row['stageP50'] = totals['p50_seconds']
            member_costs = [by_id[m]['genCost'] for m in members]
            if all(c is not None for c in member_costs):
                row['cost'] = sum(member_costs) + row['stageCost']
            # Members answer in parallel; the second-stage calls go one after another
            row['latency'] = round(max(by_id[m]['latency'] for m in members) + row['stageCalls'] * totals['p50_seconds'], 1)
        data['poc']['arms'].append(row)

    for model, info in cutoffs.items():
        maybe_seen = sum(1 for row in live_dates.values() if model in row['maybe_seen_by'])
        data['cutoffs'].append({'model': model, 'cutoff': str(info['cutoff']), 'released': str(info.get('released', '')),
                                'source': info['source'], 'url': info['url'], 'live': len(live_dates),
                                'unseenEntrez': len(live_dates), 'unseenPublic': len(live_dates) - maybe_seen})
    data['liveMonths'] = {
        'firstPublic': collections.Counter(r['first_public_date'][:7] for r in live_dates.values()),
        'entrez': collections.Counter(r['entrez_date'][:7] for r in live_dates.values()),
    }

    totals = collections.defaultdict(list)
    for key, label, v4_folder in HPO:
        v4 = load_details(os.path.join(JUDGE_AUDIT, v4_folder, 'evaluation_details.txt'))
        run = latest_run(os.path.join(OUTPUT_ROOT, f'{key}_v2', 'juanjo_classic_v2', 'gpt_5_6_terra_low'))
        v5 = load_details(os.path.join(run, 'evaluation_details.txt'))
        with open(os.path.join(run, 'summary.json'), 'r', encoding='utf-8') as f:
            summary = json.load(f)
        with open(os.path.join(EVAL_ROOT, 'bench', 'datasets', f'{key}_v2.json'), 'r', encoding='utf-8') as f:
            cases = json.load(f)
        ids = [c['id'] for c in cases]
        clinical = {c['id'] for c in cases if any(d.get('role') == 'clinical' for d in c['diagnoses'])}
        columns = {
            'v4': [position(v4[i]['eval_details']['final_resolution']) for i in ids],
            'v5orig': [strict_position(v5[i], True) for i in ids],
            'v5v2': [strict_position(v5[i], False) for i in ids],
        }
        row = {'key': key, 'label': label, 'nOriginal': len(v4), 'n': len(ids), 'nClinical': len(clinical),
               'judgeCalls': summary['judge']['calls'], 'judgeCost': summary['judge']['estimated_cost_usd'],
               'judgeErrors': len(summary['global']['cases_with_judge_errors'])}
        for name, values in columns.items():
            row[name] = metrics(values)
            totals[name].extend(values)
        if key == 'ddd_hpo':
            inside = [i for i in ids if i in clinical]
            outside = [i for i in ids if i not in clinical]
            row['split'] = {
                'withClinical': {'n': len(inside), 'orig': metrics([strict_position(v5[i], True) for i in inside]),
                                 'v2': metrics([strict_position(v5[i], False) for i in inside])},
                'withoutClinical': {'n': len(outside), 'v2': metrics([strict_position(v5[i], False) for i in outside])},
            }
        data['hpo'].append(row)
        data['geneExamples'] += [{**hpo_example(v5[case_id]), 'note': note}
                                 for ex_key, case_id, note in GENE_EXAMPLES if ex_key == key and case_id in v5]
    data['hpoSol'] = hpo_sol()
    data['hpoSyn'] = hpo_syn()
    data['hpoOpus'] = hpo_opus()
    data['hpoSermas'] = hpo_sermas()
    judges = compare_judges.compare(JUDGE_CANDIDATES, NARRATIVE_V2)
    if judges:
        judges['colors'] = {name: color for (_, name), (*_, color) in zip(compare_judges.MODELS, MODELS)}
    data['judges'] = judges
    data['gradedV3'] = graded_v3(dataset)
    data['judgeBridge'] = judge_bridge(dataset)
    data['v02'] = narrative_v02()
    data['baseline'] = narrative_baseline()
    data['extra'] = narrative_extra()
    data['hpoV3'] = hpo_v3()
    data['hpoV3Fable'] = hpo_v3_fable()
    data['sol62'] = sol62_vs_sol61()

    data['hpoTotal'] = {'label': 'Total', 'nOriginal': sum(r['nOriginal'] for r in data['hpo']),
                        'n': len(totals['v4']), 'nClinical': sum(r['nClinical'] for r in data['hpo']),
                        'judgeCalls': sum(r['judgeCalls'] for r in data['hpo']),
                        'judgeCost': round(sum(r['judgeCost'] for r in data['hpo']), 2),
                        **{name: metrics(values) for name, values in totals.items()}}
    return data


def pct(value, digits=1):
    return '—' if value is None else f'{value:.{digits}f}'.replace('.', ',') + ' %'


def num(value, digits=1):
    return '—' if value is None else f'{value:.{digits}f}'.replace('.', ',')


def thousands(value):
    return f'{value:,}'.replace(',', '.')


def p_value(p):
    return '&lt; 0,001' if p < 0.001 else num(p, 3 if p < 0.01 else 2)


def p_text(p):
    return 'p &lt; 0,001' if p < 0.001 else f'p = {p_value(p)}'


def models_table(data):
    best = {key: max(m['groups']['total'][key] for m in data['models']) for key in ('r1', 'r3', 'r5')}
    rows = []
    for m in data['models']:
        g = m['groups']['total']
        cells = ''.join(f'<td>{"<strong>" if g[k] == best[k] else ""}{pct(g[k])}{"</strong>" if g[k] == best[k] else ""}</td>'
                        for k in ('r1', 'r3', 'r5'))
        rows.append(
            f'<tr{" class=\"winner\"" if m["id"] == data["models"][0]["id"] else ""}>'
            f'<td><span class="dot" style="background:{m["color"]}"></span> <strong>{m["name"]}</strong>'
            f'{" <span class=\"badge badge-muted\">línea base</span>" if m["id"] == BASELINE else ""}</td>'
            f'{cells}<td>{pct(g["cov"])}</td><td>{num(g["avgPos"], 3)}</td>'
            f'<td>{pct(m["groups"]["realcases"]["r1"])}</td><td>{pct(g["laxR5"])}</td>'
            f'<td>{num(m["options"], 0)}</td><td>{num(m["latency"])}</td><td>{num(m["judgeCost"], 2)} $</td></tr>')
    return '\n'.join(rows)


def mcnemar_table(data):
    names = {m['id']: m['name'] for m in data['models']}
    r1, r5 = data['mcnemar']['realcases_r1']['rows'], data['mcnemar']['realcases_r5']['rows']
    rows = []
    for a, b in zip(r1, r5):
        rows.append(f'<tr><td>{names[a["id"]]}</td>'
                    f'<td>{a["wins"]} / {a["losses"]}</td><td>{num(a["net"])} pp</td><td>{p_value(a["p"])}</td>'
                    f'<td>{b["wins"]} / {b["losses"]}</td><td>{num(b["net"])} pp</td><td>{p_value(b["p"])}</td></tr>')
    return '\n'.join(rows)


def cutoffs_table(data):
    rows = []
    for c in sorted(data['cutoffs'], key=lambda c: c['cutoff']):
        rows.append(f'<tr><td>{c["model"]}</td><td>{c["cutoff"]}</td><td>{c["released"]}</td>'
                    f'<td>{c["unseenEntrez"]} de {c["live"]}</td><td>{c["unseenPublic"]} de {c["live"]}</td>'
                    f'<td><a href="{html.escape(c["url"])}">{html.escape(c["source"])}</a></td></tr>')
    return '\n'.join(rows)


def hpo_table(data):
    rows = []
    for r in data['hpo'] + [data['hpoTotal']]:
        total = r is data['hpoTotal']
        open_, close = ('<strong>', '</strong>') if total else ('', '')
        rows.append(
            f'<tr{" class=\"winner\"" if total else ""}><td>{open_}{r["label"]}{close}</td>'
            f'<td>{thousands(r["n"])}</td><td>{thousands(r["nClinical"])}</td>'
            f'<td>{pct(r["v4"]["r1"])}</td><td>{pct(r["v5orig"]["r1"])}</td><td>{open_}{pct(r["v5v2"]["r1"])}{close}</td>'
            f'<td>{pct(r["v4"]["r5"])}</td><td>{pct(r["v5orig"]["r5"])}</td><td>{open_}{pct(r["v5v2"]["r5"])}{close}</td></tr>')
    return '\n'.join(rows)


def judges_section(data):
    j = data.get('judges')
    if not j:
        return ''
    names = {'gemini-2.5-pro': 'Gemini 2.5 Pro (actual)', 'gemini-3.8-flash': 'Gemini 3.8 Flash', 'gemini-2.5-flash': 'Gemini 2.5 Flash',
             'claude-opus-5-5': 'Claude Opus 5.5'}
    taus = j['tau']['realcases_r1']
    same_order = all(v == 1 for v in taus.values())
    agreement_rows = '\n'.join(
        f'<tr><td>{html.escape(a["judge"])}</td><td>{html.escape(a["scope"])}</td><td>{pct(a["sameP1"])}</td><td>{pct(a["same2"])}</td>'
        f'<td>{num(a["kappa2"], 2)}</td><td>{pct(a["sameGrade"])}</td><td>{num(a["kappa"], 2)}</td></tr>' for a in j['agreement'])
    cost_rows = '\n'.join(
        f'<tr><td>{names.get(c["judge"], c["judge"])}</td><td>{c["calls"]}</td><td>{num(c["cost"], 2)} $</td><td>{num(c["p50"])} s</td><td>{c["errors"]}</td></tr>'
        for c in j['cost'])
    flash = next(a for a in j['agreement'] if a['judge'] == 'gemini-3.8-flash')
    rerun = next((a for a in j['agreement'] if 'repetido' in a['judge']), None)
    cost = {c['judge']: c for c in j['cost']}
    claude = next((a for a in j['agreement'] if a['judge'] == 'claude-opus-5-5'), None)
    claude_text = (f' <strong>Un juez de otra familia, Claude Opus 5.5, tampoco cambia el orden</strong> y coincide con Pro en «¿es un 2?» en el '
                   f'{pct(claude["same2"])} de las opciones, igual que Flash: la conclusión no depende de usar un juez de Google. '
                   f'No favorece a Claude Opus 5, que con él saca un punto menos que con Pro.' if claude else '')
    return f'''
  <div class="section">
    <div class="section-title">Prueba de jueces · mismas listas, {len(j['judges'])} jueces</div>
    <div class="callout callout-info">
      Paso 6 del ROADMAP: si el orden de los modelos no cambia con un juez más barato, se puede usar el barato. Se han vuelto a
      puntuar las listas de los seis modelos con Gemini 3.8 Flash y Gemini 2.5 Flash, sin generar listas nuevas. Para saber cuánto
      varía el propio juez actual, Gemini 2.5 Pro se ha repetido sobre las listas de Terra 5.6.
      <strong>{"El orden de los modelos en casos reales no cambia con ningún juez." if same_order else "El orden de los modelos cambia con algún juez."}</strong>
      Gemini 3.8 Flash coincide con Pro en «¿es un 2 o no?» en el {pct(flash['same2'])} de las opciones{f", casi lo mismo que Pro consigo mismo ({pct(rerun['same2'])})" if rerun else ""},
      y cuesta {num(cost['gemini-2.5-pro']['cost'] / max(cost['gemini-3.8-flash']['cost'], 0.01), 0)} veces menos. Falta lo decisivo: cuál de los dos se
      parece más al criterio de David (<a href="tareas-david/02-escala-del-juez.md">tarea 2</a>).{claude_text}
    </div>
    <div class="viz-panel">
      <div class="viz-panel-title"><span>Acierto en casos reales según el juez</span>
        <div class="viz-tabs" id="judge-tabs">
          <button type="button" class="viz-tab active" data-k="r1">R@1</button>
          <button type="button" class="viz-tab" data-k="r5">R@5</button>
        </div>
      </div>
      <div class="viz-panel-sub">Cada fila es un modelo; cada marca, la nota estricta que le da un juez sobre las mismas listas
        (<code>live</code>+<code>urg</code>, 210 casos). Si las marcas de una fila están juntas, el juez no cambia la conclusión.</div>
      <div class="svg-wrap"><svg id="judge-svg" class="svg-chart" viewBox="0 0 680 320" role="img" aria-label="Acierto de cada modelo según el juez"></svg></div>
      <div class="viz-legend">
        <span class="viz-legend-item"><svg width="12" height="12"><circle cx="6" cy="6" r="5" fill="#1e293b"/></svg>Gemini 2.5 Pro (actual)</span>
        <span class="viz-legend-item"><svg width="12" height="12"><rect x="1.5" y="1.5" width="9" height="9" transform="rotate(45 6 6)" fill="#fff" stroke="#1e293b" stroke-width="2"/></svg>Gemini 3.8 Flash</span>
        <span class="viz-legend-item"><svg width="12" height="12"><rect x="2" y="2" width="8" height="8" fill="#94a3b8"/></svg>Gemini 2.5 Flash</span>
        <span class="viz-legend-item"><svg width="12" height="12"><path d="M6 1 L11 10 L1 10 Z" fill="#eb6834"/></svg>Claude Opus 5.5</span>
      </div>
    </div>
    <h3>Coincidencia con Gemini 2.5 Pro</h3>
    <div class="table-scroll">
    <table class="num">
      <thead><tr><th>Juez</th><th>Sobre</th><th>Mismo acierto en P1 (por caso)</th><th>Mismo «2 o no» (por opción)</th><th>Kappa «2 o no»</th>
        <th>Misma nota 2/1/0</th><th>Kappa 2/1/0</th></tr></thead>
      <tbody>
{agreement_rows}
      </tbody>
    </table>
    </div>
    <p class="note">La nota estricta solo usa la frontera «2 o no». Las diferencias de Flash están sobre todo entre 1 y 0, que solo afecta a la
      nota laxa. Gemini 3.8 Flash da algo más de aciertos estrictos que Pro (1–4 puntos según el modelo): no se pueden mezclar cifras de
      jueces distintos; si se cambia de juez, se re-puntúa todo.</p>
    <h3>Coste y latencia del juez (seis modelos, 300 casos cada uno)</h3>
    <div class="table-scroll">
    <table class="num">
      <thead><tr><th>Juez</th><th>Llamadas</th><th>Coste estimado</th><th>Mediana por llamada</th><th>Casos con error</th></tr></thead>
      <tbody>
{cost_rows}
      </tbody>
    </table>
    </div>
    <p class="note">Precios de Google: Gemini 3.8 Flash 0,75 $ / 3,75 $ por millón de tokens hasta el 31-dic-2026 (el doble después).
      Gemini 2.5 Flash razona sin límite por defecto y gasta más tokens que 3.8 Flash. Claude Opus 5.5 con esfuerzo <code>low</code>,
      4 $ / 20 $ por millón de tokens.</p>
  </div>
'''


def cents(usd):
    return '—' if usd is None else num(usd * 100, 2) + ' c$'


def rerun_section(data):
    r = data.get('rerun')
    if not r:
        return ''
    models = r['models']
    head = ''.join(f'<th>{m["name"]} 1.ª</th><th>2.ª</th><th>Cambian (gana / pierde)</th><th>p</th>' for m in models)
    rows = []
    for key, label, _ in REAL_SPLIT:
        cells = ''.join(f'<td>{pct(g["first"]["r1"])}</td><td>{pct(g["second"]["r1"])}</td>'
                        f'<td>{g["change"]["wins"]} / {g["change"]["losses"]}</td><td>{p_value(g["change"]["p"])}</td>'
                        for g in (m['groups'][key] for m in models))
        rows.append(f'<tr><td>{label}</td><td>{models[0]["groups"][key]["n"]}</td>{cells}</tr>')
    cross_rows = '\n'.join(
        f'<tr><td>Sol {c["sol"]}.ª frente a Terra {c["terra"]}.ª</td>' + ''.join(
            f'<td>{pct(c["groups"][key]["sol"])} / {pct(c["groups"][key]["terra"])}</td>'
            f'<td>{c["groups"][key]["test"]["wins"]} / {c["groups"][key]["test"]["losses"]}</td><td>{p_value(c["groups"][key]["test"]["p"])}</td>'
            for key in ('realcases', 'realRare', 'realCommon')) + '</tr>' for c in r['cross'])
    flips = {m['name']: m['groups']['realcases']['change']['wins'] + m['groups']['realcases']['change']['losses'] for m in models}
    n = models[0]['groups']['realcases']['n']
    moves = [abs(m['groups']['realcases']['second']['r1'] - m['groups']['realcases']['first']['r1']) for m in models]
    rare_move = max(models, key=lambda m: abs(m['groups']['realRare']['second']['r1'] - m['groups']['realRare']['first']['r1']))
    real_p = [c['groups']['realcases']['test']['p'] for c in r['cross']]
    rare_p = [c['groups']['realRare']['test']['p'] for c in r['cross']]
    holds = all(p < 0.05 for p in real_p)
    names = ' y '.join(m['name'] for m in models)
    pooled = r.get('pooled')
    pooled_text = ''
    if pooled:
        cross_rows += '\n<tr class="winner"><td><strong>Las dos ejecuciones de cada modelo</strong></td>' + ''.join(
            f'<td>{pct(pooled[key]["a"])} / {pct(pooled[key]["b"])}</td><td>{pooled[key]["wins"]} / {pooled[key]["losses"]}</td>'
            f'<td>{p_value(pooled[key]["p"])}</td>' for key in ('realcases', 'realRare', 'realCommon')) + '</tr>'
        rare, real, common = pooled['realRare'], pooled['realcases'], pooled['realCommon']
        pooled_text = (f' <strong>Juntando las dos ejecuciones de cada modelo</strong>, Sol supera a Terra en raras reales '
                       f'({pct(rare["a"])} frente a {pct(rare["b"])}, {p_text(rare["p"])}) y en el conjunto de casos reales '
                       f'({pct(real["a"])} frente a {pct(real["b"])}, {p_text(real["p"])}); en no raras empatan '
                       f'({pct(common["a"])} frente a {pct(common["b"])}). La ventaja en raras es de unos '
                       f'{num(rare["a"] - rare["b"])} puntos, no los {num(models[-1]["groups"]["realRare"]["first"]["r1"] - models[0]["groups"]["realRare"]["first"]["r1"])} '
                       f'de la 1.ª ejecución: con 210 casos, una sola ejecución no basta para decidir entre dos modelos cercanos.')
    return f'''
  <div class="section">
    <div class="section-title">Variabilidad entre ejecuciones · {names}, dos veces cada uno</div>
    <div class="callout callout-info">
      Si se repite exactamente la misma ejecución (mismo modelo, prompt, casos y juez), las respuestas no salen idénticas. Para saber
      cuánto pesa eso, {names} low se han ejecutado una segunda vez sobre los 300 casos: generan, traducen, etiquetan y el juez puntúa de nuevo.
      En casos reales cambian {" y ".join(f"{v} ({k})" for k, v in flips.items())} de {n} casos (acierto en una ejecución y fallo en la
      otra), en las dos direcciones, así que la cifra de casos reales se mueve como mucho {num(max(moves))} puntos. En grupos más pequeños
      se mueve más: {rare_move["name"]} pasa de {pct(rare_move["groups"]["realRare"]["first"]["r1"])} a
      {pct(rare_move["groups"]["realRare"]["second"]["r1"])} en raras reales (116 casos).
      <strong>{"La ventaja de Sol sobre Terra se mantiene en todas las combinaciones de ejecuciones" if holds else "La ventaja de Sol sobre Terra no se mantiene en todas las combinaciones de ejecuciones"}</strong>
      (casos reales, p entre {p_value(min(real_p))} y {p_value(max(real_p))}; raras reales, entre {p_value(min(rare_p))} y {p_value(max(rare_p))}).{pooled_text}
    </div>
    <div class="table-scroll">
    <table class="num">
      <thead><tr><th>Grupo</th><th>Casos</th>{head}</tr></thead>
      <tbody>
{chr(10).join(rows)}
      </tbody>
    </table>
    </div>
    <h3>Sol frente a Terra con cada pareja de ejecuciones (R@1)</h3>
    <div class="table-scroll">
    <table class="num">
      <thead><tr><th>Ejecuciones</th><th>Casos reales: Sol / Terra</th><th>Gana / pierde</th><th>p</th>
        <th>Raras reales</th><th>Gana / pierde</th><th>p</th><th>No raras reales</th><th>Gana / pierde</th><th>p</th></tr></thead>
      <tbody>
{cross_rows}
      </tbody>
    </table>
    </div>
    <p class="note">Cambian: casos que acierta la 2.ª ejecución y no la 1.ª, y al revés. Una diferencia entre dos modelos solo dice algo si
      supera lo que varía un modelo consigo mismo. «Las dos ejecuciones»: en cada caso, aciertos de Sol (0, 1 o 2) menos aciertos de Terra;
      gana y pierde cuentan los casos en que esa resta es positiva o negativa, con una prueba de signos exacta. Las cifras del resto del
      informe son las de la 1.ª ejecución. El juez también varía: con las mismas listas de Terra, una segunda llamada a Gemini 2.5 Pro
      cambia el 5,7 % de las notas y el acierto en P1 en 8 de 300 casos (R@1 61,3 % frente a 60,0 %).</p>
  </div>
'''


def grade_text(grade, position):
    if grade == 2:
        return f'<strong>acierto</strong> (nota 2, P{position})'
    if grade == 1:
        return 'no cuenta (nota 1, relacionada)'
    if grade == 0:
        return 'no cuenta (nota 0, otra enfermedad)'
    return '—'


def gene_explainer(data):
    examples = data.get('geneExamples')
    if not examples:
        return ''
    rows = '\n'.join(
        f'<tr><td>{html.escape(e["gold"])}</td><td>{html.escape(e["clinical"]) if e["clinical"] else "<em>ninguno</em>"}</td>'
        f'<td>«{html.escape(e["answer"])}» (P{e["position"]})</td><td>{grade_text(e["gradeGold"], e["position"])}</td>'
        f'<td>{grade_text(e["gradeClinical"], e["position"]) if e["clinical"] else grade_text(e["gradeGold"], e["position"])}</td>'
        f'<td>{html.escape(e["note"])}</td></tr>' for e in examples)
    return f'''
    <h3>Qué quiere decir «con gen» y «sin gen»</h3>
    <div class="explain">
      <div class="card"><div class="card-label">El mismo cuadro, varios genes</div>
        <p>Muchas enfermedades raras se deben a uno de varios genes posibles. El síndrome de Noonan lo causan más de diez genes distintos y
           la anemia de Fanconi más de veinte. Los síntomas son prácticamente los mismos; cuál es el gen solo lo dice un estudio genético.</p></div>
      <div class="card"><div class="card-label">El dataset pone el gen</div>
        <p>En DDD y LIRICAL el diagnóstico de referencia (el gold) es la enfermedad con su gen: «SOS1-related Noonan syndrome», síndrome
           de Noonan por SOS1. Es el diagnóstico final, el que se tiene después del estudio genético.</p></div>
      <div class="card"><div class="card-label">El modelo solo ve síntomas</div>
        <p>DxGPT recibe la lista de síntomas del paciente (términos HPO), sin ningún resultado genético. Con eso, lo que diría un buen
           clínico es «síndrome de Noonan», y después pediría el panel de genes para saber cuál.</p></div>
    </div>
    <p style="margin-top:14px">Si solo vale el gold <strong>con gen</strong>, responder «Noonan syndrome» es una enfermedad relacionada (nota 1)
      y no cuenta como acierto, aunque es justo lo que se puede saber sin estudio genético. Por eso a cada gold con gen se le ha añadido,
      cuando tiene sentido, su nombre <strong>sin gen</strong> («Noonan syndrome»), y la cifra «con gen o sin gen» acepta cualquiera de los
      dos. Si el modelo nombra el gen y acierta, cuenta en las dos. Ejemplos reales del dataset DDD, con la respuesta de Terra 5.6:</p>
    <div class="table-scroll">
    <table>
      <thead><tr><th>Gold del dataset</th><th>Nombre sin gen añadido</th><th>Respuesta de Terra</th><th>Solo gold con gen</th>
        <th>Gold con gen o sin gen</th><th>Por qué</th></tr></thead>
      <tbody>
{rows}
      </tbody>
    </table>
    </div>
    <p class="note">Si al quitar el gen solo queda un rasgo («CHD8-related autism» → «autism»), no se añade nombre sin gen: describe al
      paciente pero no dice qué enfermedad tiene, y esos casos no se pueden resolver sin estudio genético. Los nombres sin gen los propuso
      Gemini 2.5 Pro y están pendientes de revisión clínica (<a href="tareas-david/README.md">tarea 3 de David</a>). La posición (P1, P2…)
      es el lugar de la respuesta en la lista del modelo.</p>
'''


def legend_dot(color, label, hollow=False):
    mark = (f'<circle cx="6" cy="6" r="4.5" fill="#fff" stroke="{color}" stroke-width="2"/>' if hollow
            else f'<circle cx="6" cy="6" r="5" fill="{color}"/>')
    return f'<span class="viz-legend-item"><svg width="12" height="12">{mark}</svg>{label}</span>'


def chart_panel(chart_id, title, sub, legend, tab_groups):
    """A viz panel whose SVG the chart script fills in; tab_groups is a list of (id suffix, [(value, label)])."""
    groups = ''.join(
        f'<div class="viz-tabs" id="{chart_id}-{suffix}">'
        + ''.join(f'<button type="button" class="viz-tab{" active" if i == 0 else ""}" data-k="{value}">{label}</button>'
                  for i, (value, label) in enumerate(buttons)) + '</div>'
        for suffix, buttons in tab_groups)
    return f'''
    <div class="viz-panel" style="margin:16px 0">
      <div class="viz-panel-title"><span>{title}</span>
        <div style="display:flex;gap:8px;flex-wrap:wrap">{groups}</div>
      </div>
      <div class="viz-panel-sub">{sub}</div>
      <div class="svg-wrap"><svg id="{chart_id}-svg" class="svg-chart" viewBox="0 0 680 240" role="img" aria-label="{title}"></svg></div>
      <div class="viz-legend">{''.join(legend)}</div>
    </div>'''


METRIC_TABS = ('tabs', [('r1', 'R@1'), ('r5', 'R@5')])


def model_color(data, mid):
    return next(m['color'] for m in data['models'] if m['id'] == mid)


def hpo_sol_section(data):
    s = data.get('hpoSol')
    if not s or not s['rows']:
        return ''
    labels = {'terra': 'Terra 5.6', 'sol': 'gpt-6.1-sol'}

    def row(r, total=False):
        o, c = ('<strong>', '</strong>') if total else ('', '')
        return (f'<tr{" class=\"winner\"" if total else ""}><td>{o}{r["label"]}{c}</td><td>{thousands(r["n"])}</td>'
                f'<td>{pct(r["terra"]["r1"])}</td><td>{o}{pct(r["sol"]["r1"])}{c}</td><td>{r["r1"]["wins"]} / {r["r1"]["losses"]}</td><td>{p_value(r["r1"]["p"])}</td>'
                f'<td>{pct(r["terraGene"]["r1"])}</td><td>{pct(r["solGene"]["r1"])}</td>'
                f'<td>{pct(r["terra"]["r5"])}</td><td>{o}{pct(r["sol"]["r5"])}{c}</td><td>{p_value(r["r5"]["p"])}</td>'
                f'<td>{pct(r["lengthHit"]["terra"])}</td><td>{pct(r["lengthHit"]["sol"])}</td><td>{p_value(r["length"]["p"])}</td></tr>')

    t = s['total']
    done = len(s['rows'])
    pending = (f' Faltan {", ".join(s["pending"])}: la tabla se completa al volver a generar el informe.' if s['pending'] else '')
    progress = f'{done} de {len(HPO)} datasets terminados' if s['pending'] else f'Los {done} datasets'
    even = [r for r in s['rows'] if r['r1']['p'] >= 0.05]
    flash, example = s.get('flash'), s.get('example')
    flash_text = (f'<p><strong>Con Gemini 3.8 Flash de juez la ventaja de Sol se mantiene:</strong> R@1 {pct(flash["terra"]["r1"])} con Terra y '
                  f'{pct(flash["sol"]["r1"])} con Sol ({flash["r1"]["wins"]} / {flash["r1"]["losses"]}, {p_text(flash["r1"]["p"])}) '
                  f'sobre {thousands(flash["n"])} casos.</p>' if flash else '')
    if example:
        g = example['grades']
        share = lambda k: f'{g[k][0]} de {g[k][1]}'
        flash_text += f'''
    <div class="callout callout-warn">
      <strong>Dónde se separan los jueces: un sinónimo que Pro no reconoce.</strong> En MyGene2, {example["cases"]} casos tienen como gold
      «{html.escape(JUDGE_EXAMPLE[1])}» (OMIM 108145), que es la misma enfermedad que «distal arthrogryposis type 5» (DA5, gen PIEZO2;
      sinónimo en MONDO). «Distal arthrogryposis type 5D» es otra enfermedad (gen ECEL1, OMIM 615065). Pro lo hace al revés: da un 2
      a «type 5» en {share("pro_da5")} veces y a «type 5D» en {share("pro_da5d")}. Flash da un 2 a «type 5» en {share("flash_da5")} y a
      «type 5D» en {share("flash_da5d")}. Sobre todo por este gold, R@1 de Sol en MyGene2 es {pct(example["solR1"]["pro"])} con Pro y
      {pct(example["solR1"]["flash"])} con Flash. Ninguno de los dos jueces ve los códigos OMIM: pasarle al juez los sinónimos del gold
      (MONDO u Orphanet) evitaría el problema con cualquiera de los dos.
    </div>
'''
    judge_rows = '\n'.join(
        f'<tr><td>{labels[j["model"]]}</td><td>{thousands(j["cases"])}</td><td>{pct(j["sameP1"])}</td><td>{pct(j["same2"])}</td>'
        f'<td>{num(j["kappa2"], 2)}</td><td>{pct(j["sameGrade"])}</td><td>{pct(j["proR1"])}</td><td>{pct(j["flashR1"])}</td></tr>'
        for j in s['judges'])
    judges = f'''
    <h3>Juez más barato en raras: Gemini 3.8 Flash frente a Gemini 2.5 Pro</h3>
    <div class="table-scroll">
    <table class="num">
      <thead><tr><th>Listas de</th><th>Casos</th><th>Mismo acierto en P1 (por caso)</th><th>Mismo «2 o no» (por opción)</th><th>Kappa «2 o no»</th>
        <th>Misma nota 2/1/0</th><th>R@1 con Pro</th><th>R@1 con Flash</th></tr></thead>
      <tbody>
{judge_rows}
      </tbody>
    </table>
    </div>
    <p class="note">Mismas listas puntuadas por los dos jueces, gold con gen o sin gen. En <code>narrative_v2</code> Flash coincidía con Pro en
      «¿es un 2?» en el 98,0 % de las opciones; en raras, donde la frontera entre el nombre con gen y sin gen es más fina, es la cifra de arriba.</p>
{flash_text}''' if s['judges'] else ''
    return f'''
  <div class="section">
    <div class="section-title">Raras HPO v2 · Terra 5.6 frente a gpt-6.1-sol</div>
    <div class="callout callout-info">
      En <code>narrative_v2</code>, gpt-6.1-sol acierta unos 11 puntos más que Terra en raras, pero sobre solo 116 casos. Aquí se comprueba
      con las listas HPO: Sol genera las suyas con el mismo prompt y parámetros que las de Terra de julio, y las puntúa el mismo juez
      (Gemini 2.5 Pro). {progress}, {thousands(t["n"])} casos.{pending}
      {"Hasta ahora, R" if s["pending"] else "R"}@1 {pct(t["terra"]["r1"])} con Terra y <strong>{pct(t["sol"]["r1"])} con Sol</strong> ({t["r1"]["wins"]} casos ganados y
      {t["r1"]["losses"]} perdidos, {p_text(t["r1"]["p"])}); R@5 {pct(t["terra"]["r5"])} y {pct(t["sol"]["r5"])}.
      {"" if s["pending"] or not even else f"En {' y '.join(r['label'] for r in even)} ({' y '.join(str(r['n']) for r in even)} casos) la diferencia de R@1 está dentro del azar."}
    </div>
{chart_panel('hposol', 'Terra 5.6 frente a gpt-6.1-sol, por dataset',
             'Cada fila es un dataset de HPO v2 y la línea une los dos modelos. Juez Gemini 2.5 Pro, gold con gen o sin gen.',
             [legend_dot(model_color(data, 'terra56'), 'Terra 5.6'), legend_dot(model_color(data, 'sol61'), 'gpt-6.1-sol')], [METRIC_TABS])}
    <div class="table-scroll">
    <table class="num">
      <thead><tr><th>Dataset</th><th>Casos</th><th>R@1 Terra</th><th>R@1 Sol</th><th>Sol gana / pierde</th><th>p</th>
        <th>R@1 Terra, solo con gen</th><th>R@1 Sol, solo con gen</th><th>R@5 Terra</th><th>R@5 Sol</th><th>p R@5</th>
        <th>R@5* Terra</th><th>R@5* Sol</th><th>p R@5*</th></tr></thead>
      <tbody>
{chr(10).join(row(r) for r in s["rows"])}
{row(t, True) if done > 1 else ""}
      </tbody>
    </table>
    </div>
    <p class="note">Gold con gen o sin gen salvo en las columnas «solo con gen». R@5*: acierto contado solo dentro del número de opciones
      que dio Terra en ese caso, para que Sol no gane por dar listas más largas. Sol: {cents(s["cost"])} de generación por caso y
      {num(s["latency"])} s de latencia mediana; juez {num(s["judgeCost"], 2)} $ en estos datasets.</p>
{judges}
  </div>
'''


def hpo_syn_section(data):
    s = data.get('hpoSyn')
    if not s or not s['rows']:
        return ''
    labels = {'terra': 'Terra 5.6', 'sol': 'gpt-6.1-sol'}
    judges = {'pro': 'Gemini 2.5 Pro', 'flash': 'Gemini 3.8 Flash'}
    rows = '\n'.join(
        f'<tr><td>{judges[r["judge"]]}</td><td>{labels[r["model"]]}</td><td>{", ".join(r["datasets"])}</td><td>{thousands(r["n"])}</td>'
        f'<td>{pct(r["before"]["r1"])}</td><td>{pct(r["after"]["r1"])}</td><td>{r["test"]["wins"]} / {r["test"]["losses"]}</td>'
        f'<td>{p_value(r["test"]["p"])}</td><td>{pct(r["before"]["r5"])}</td><td>{pct(r["after"]["r5"])}</td></tr>' for r in s['rows'])
    agreement = '\n'.join(
        f'<tr><td>{labels[a["model"]]}</td><td>{thousands(a["n"])}</td><td>{pct(a["v2"]["sameP1"])}</td><td>{pct(a["syn"]["sameP1"])}</td>'
        f'<td>{pct(a["v2"]["pro"])} / {pct(a["v2"]["flash"])}</td><td>{pct(a["syn"]["pro"])} / {pct(a["syn"]["flash"])}</td></tr>'
        for a in s['agreement'])
    example = ''
    if {'v2', 'syn'} <= set(s['example']):
        e = s['example']
        share = lambda v, k: f'{e[v][k][0]} de {e[v][k][1]}'
        example = (f'En el ejemplo de MyGene2, Pro da ahora un 2 a «type 5» en {share("syn", "da5")} opciones (antes {share("v2", "da5")}) y '
                   f'a «type 5D», que es otra enfermedad, en {share("syn", "da5d")} (antes {share("v2", "da5d")}).')
    return f'''
  <div class="section">
    <div class="section-title">Raras HPO v2 · prueba: sinónimos del gold para el juez</div>
    <div class="callout callout-info">
      El juez solo ve el nombre del gold. Si el dataset usa un nombre poco habitual, el juez puede no reconocer un sinónimo, como
      pasaba con la artrogriposis distal tipo 5. Prueba: añadir al gold los sinónimos exactos que da MONDO (la ontología de
      enfermedades de Monarch) para su código OMIM, y volver a puntuar las mismas listas con los mismos jueces. Solo cambia lo que se
      da por bueno, y viene de una fuente curada, no de un LLM. {example}
    </div>
    <div class="table-scroll">
    <table class="num">
      <thead><tr><th>Juez</th><th>Listas de</th><th>Datasets</th><th>Casos</th><th>R@1 gold v2</th><th>R@1 con sinónimos</th>
        <th>Gana / pierde</th><th>p</th><th>R@5 gold v2</th><th>R@5 con sinónimos</th></tr></thead>
      <tbody>
{rows}
      </tbody>
    </table>
    </div>
    <h3>¿Se acercan los dos jueces?</h3>
    <div class="table-scroll">
    <table class="num">
      <thead><tr><th>Listas de</th><th>Casos</th><th>Mismo acierto en P1, gold v2</th><th>Con sinónimos</th>
        <th>R@1 Pro / Flash, gold v2</th><th>Con sinónimos</th></tr></thead>
      <tbody>
{agreement}
      </tbody>
    </table>
    </div>
    <p class="note">Solo datasets puntuados por los dos jueces con los dos gold. Los sinónimos salen de
      <code>data29/data-repos/hpo-v2/gold_synonyms.py</code> (API de Monarch; solo sinónimos exactos, sin códigos Orphanet porque suelen
      ser grupos). Es una prueba: el dataset oficial sigue siendo HPO v2.</p>
  </div>
'''


def graded_table(s, version):
    keys = (('realcases', 'Casos reales'), ('realRare', 'Raras reales'), ('total', 'Total'))
    head = ''.join(f'<th>{label}: v2</th><th>{version}</th><th>Gana / pierde</th>' for _, label in keys)
    rows = '\n'.join(
        f'<tr><td><span class="dot" style="background:{m["color"]}"></span> {m["name"]}</td>'
        + ''.join(f'<td>{pct(m["groups"][k]["v2"]["r1"])}</td><td>{pct(m["groups"][k]["v3"]["r1"])}</td>'
                  f'<td>{m["groups"][k]["r1"]["wins"]} / {m["groups"][k]["r1"]["losses"]}</td>' for k, _ in keys) + '</tr>'
        for m in s['models'])
    return f'''
    <div class="table-scroll">
    <table class="num">
      <thead><tr><th>R@1</th>{head}</tr></thead>
      <tbody>
{rows}
      </tbody>
    </table>
    </div>'''


def judge_bridge_block(data):
    s = data.get('judgeBridge')
    if not s:
        return ''
    a = s['agreement']
    pro_order, flash_order = s['order']['pro'], s['order']['flash']
    moved = [i for i, (a, b) in enumerate(zip(pro_order, flash_order)) if a != b]
    if not moved:
        order = 'ordena los modelos igual que Pro en casos reales'
    elif len(moved) == 2 and moved[1] == moved[0] + 1:
        r1 = {m['name']: m['groups']['realcases']['pro']['r1'] for m in s['models']}
        gap = abs(r1[pro_order[moved[0]]] - r1[pro_order[moved[1]]])
        order = (f'ordena los modelos igual que Pro en casos reales salvo {pro_order[moved[0]]} y {pro_order[moved[1]]}, que se cruzan '
                 f'(con Pro estaban a {num(gap)} puntos)')
    else:
        order = f'ordena los modelos en casos reales así: {", ".join(flash_order)} (tau {num(s["tau"], 2)} con Pro)'
    st = s.get('solTerra')
    sol_terra = (f' Sol frente a Terra 5.6 con Flash: {st["flash"]["realcases"]["wins"]} / {st["flash"]["realcases"]["losses"]} en casos reales '
                 f'({p_text(st["flash"]["realcases"]["p"])}) y {st["flash"]["realRare"]["wins"]} / {st["flash"]["realRare"]["losses"]} en raras reales '
                 f'({p_text(st["flash"]["realRare"]["p"])}).') if st else ''
    return f'''
    <h3>Puente a Gemini 3.8 Flash, el juez de referencia desde el 3-nov</h3>
    <div class="callout callout-info">
      Google retira Gemini 2.5 Pro el 1-dic-2026: desde ese día las peticiones a <code>gemini-2.5-pro</code> se contestan con
      Gemini 3.8 Flash. Flash pasa a ser el juez de referencia, y antes de esa fecha se puntúan con él las mismas listas de los
      {len(s["models"])} modelos y con la misma rúbrica (<code>graded_v3</code>), para enlazar las dos series. Con las mismas listas, Flash
      {order}; coincide con Pro en el acierto en P1 en el {pct(a["sameP1"])} de los casos y en «¿es un 2?» en el {pct(a["same2"])} de las
      {thousands(a["options"])} opciones (kappa {num(a["kappa2"], 2)}).{sol_terra} Coste del juez Flash: ≈ {num(s["cost"], 2)} $ para los
      {len(s["models"])} modelos. Desde el 1-dic, <code>utils/llm</code> se niega a usar <code>gemini-2.5-pro</code> (evaluadores y scripts de datos), para que
      ningún resultado lleve el nombre de un modelo que no lo ha producido, y cada llamada guarda qué modelo contestó.
    </div>
{chart_panel('bridge', 'R@1 con Gemini 2.5 Pro y con Gemini 3.8 Flash, los dos con <code>graded_v3</code>',
             'Punto hueco: Gemini 2.5 Pro; punto lleno: Gemini 3.8 Flash. Mismas listas y misma rúbrica.',
             [legend_dot('#475569', 'Gemini 2.5 Pro', True), legend_dot('#475569', 'Gemini 3.8 Flash')],
             [('tabs', [('realcases', 'Casos reales'), ('realRare', 'Raras reales'), ('total', 'Total')])])}'''


def graded_v3_section(data):
    s = data.get('gradedV3')
    if not s:
        return ''
    c, p1 = s['consistency'], s['p1']
    share = lambda v: f'{c[v]["differ"]} de {thousands(c[v]["repeated"])} ({pct(100 * c[v]["differ"] / c[v]["repeated"])})'
    moves = s['moves']
    same_order = s['order']['v2'] == s['order']['v3']
    order = ('El orden de los modelos en casos reales no cambia.' if same_order else
             f'El orden en casos reales pasa de {", ".join(s["order"]["v2"])} a {", ".join(s["order"]["v3"])}.')
    example = ''
    if 'example' in s:
        e = s['example']
        example = (f' En su ejemplo, la P1 de Terra 5.6 («{e["v3"][0]}») pasa de {e["v2"][1]} a {e["v3"][1]}.')
    sol_terra = ''
    if 'solTerra' in s:
        st = s['solTerra']
        sol_terra = (f' Sol frente a Terra 5.6 en raras reales: {st["v2"]["realRare"]["wins"]} / {st["v2"]["realRare"]["losses"]} con v2 '
                     f'y {st["v3"]["realRare"]["wins"]} / {st["v3"]["realRare"]["losses"]} con v3 ({p_text(st["v3"]["realRare"]["p"])}).')
    return f'''
  <div class="section">
    <div class="section-title">Punto 6 de Julián · juez con <code>graded_v3</code> (adoptado)</div>
    <div class="callout callout-info">
      La rúbrica decía qué nota lleva «X con Y» frente a «X», pero no una respuesta que nombra el gold y añade una causa o una complicación,
      y el juez la puntuaba distinto según el orden de las palabras. <code>graded_v3</code> da un 2 cuando la opción afirma el diagnóstico de
      referencia aunque añada causa o complicación, salvo las disyuntivas («A o B») y otra enfermedad cuyo nombre lo contiene. Además, cada
      opción repetida (mismo caso, gold y texto) se puntúa una sola vez y la nota se reutiliza en todos los modelos. Se vuelven a puntuar las
      mismas listas de {s["n"]} modelos con el mismo juez, Gemini 2.5 Pro.{example}
      {order} Las respuestas iguales con notas distintas pasan de {share("v2")} a {share("v3")}.{sol_terra}
    </div>
    <div class="callout callout-warn">
      <strong>Decidido el 30-oct-2026 (Julián): se adopta <code>graded_v3</code> y la rúbrica deja de ajustarse con contraejemplos</strong>,
      porque con cualquier dataset saldrá alguno. Criterio: la enfermedad que propone el modelo es la misma entidad si está relacionada con
      el gold y se trata de la misma forma. Con v3, {p1["gains"]} casos pasan a acertar en P1 y {p1["losses"]} dejan de hacerlo; entre los que
      suben hay respuestas que la regla escrita no buscaba pero que encajan en ese criterio, como «Stevens-Johnson / NET» para NET o
      «herpangina» para faringoamigdalitis aguda. {p1["reused"]} de esas ganancias vienen de una nota reutilizada. Se probó una versión más
      estricta (v3b: disyuntivas nunca 2 y cada opción puntuada dos veces) sobre las 178 opciones que cambiaban (3,57 $) y se descartó con
      esta decisión. <code>graded_v3</code> es el juez por defecto desde ahora; las cifras de este informe siguen con v2 hasta volver a
      puntuar con <code>narrative_v2</code> v0.2.
    </div>
{chart_panel('gradedv3', 'R@1 con el juez anterior y con <code>graded_v3</code>',
             'Punto hueco: <code>graded_v2</code>; punto lleno: <code>graded_v3</code>. Mismas listas y mismo juez, Gemini 2.5 Pro.',
             [legend_dot('#475569', 'graded_v2', True), legend_dot('#475569', 'graded_v3 (adoptado)')],
             [('tabs', [('realcases', 'Casos reales'), ('realRare', 'Raras reales'), ('total', 'Total')])])}
{graded_table(s, 'v3')}
{judge_bridge_block(data)}
    <p class="note">Gana / pierde: casos que acierta en P1 con v3 y no con v2, y al revés. Notas que cambian entre v2 y v3:
      de 1 a 2, {thousands(moves.get("12", 0))}; de 2 a 1, {thousands(moves.get("21", 0))}; de 0 a 1, {thousands(moves.get("01", 0))};
      de 1 a 0, {thousands(moves.get("10", 0))}. Parte es el ruido del juez y no la regla nueva. Juez v3: {s["cost"]["calls"]} llamadas,
      {thousands(s["cost"]["reused"])} notas reutilizadas, ≈ {num(s["cost"]["v3"], 2)} $.</p>
  </div>
'''


def hpo_opus_section(data):
    s = data.get('hpoOpus')
    if not s:
        return ''
    sol_cost = data.get('hpoSol', {}).get('cost')

    def row(r, total=False):
        o, c = ('<strong>', '</strong>') if total else ('', '')
        return (f'<tr{" class=\"winner\"" if total else ""}><td>{o}{r["label"]}{c}</td><td>{thousands(r["n"])}</td>'
                f'<td>{pct(r["terra"]["r1"])}</td><td>{o}{pct(r["sol"]["r1"])}{c}</td><td>{pct(r["opus"]["r1"])}</td>'
                f'<td>{r["r1"]["wins"]} / {r["r1"]["losses"]}</td><td>{p_value(r["r1"]["p"])}</td>'
                f'<td>{pct(r["terra"]["r5"])}</td><td>{o}{pct(r["sol"]["r5"])}{c}</td><td>{pct(r["opus"]["r5"])}</td></tr>')
    t = s['total']
    rows = '\n'.join([row(r) for r in s['rows']] + [row(t, True)])
    cost_text = (f'Opus cuesta {cents(s["cost"])} por caso en generación, frente a {cents(sol_cost)} de Sol.' if sol_cost
                 else f'Opus cuesta {cents(s["cost"])} por caso en generación.')
    return f'''
  <div class="section">
    <div class="section-title">Raras HPO v2 · Claude Opus 5 frente a Sol y Terra</div>
    <div class="callout callout-info">
      En <code>narrative_v2</code> Claude Opus 5 es el mejor en casos reales no raros, pero en raras reales queda por detrás de Sol.
      Para comprobarlo con más casos se pasa Opus 5 (esfuerzo <code>low</code>, mismo prompt y juez Gemini 2.5 Pro) por los cuatro datasets
      pequeños de HPO v2. <strong>Opus queda por detrás de los dos</strong>: R@1 {pct(t["opus"]["r1"])} frente a {pct(t["sol"]["r1"])} de Sol
      ({t["r1"]["wins"]} / {t["r1"]["losses"]}, {p_text(t["r1"]["p"])}) y {pct(t["terra"]["r1"])} de Terra
      ({t["terraR1"]["losses"]} / {t["terraR1"]["wins"]} a favor de Terra, {p_text(t["terraR1"]["p"])}). En R@5 tampoco lo compensa,
      aunque da {num(s["options"], 0)} opciones (mediana): {pct(t["opus"]["r5"])} frente a {pct(t["sol"]["r5"])}.
      No es que nombre la enfermedad de forma menos precisa: contando también las notas 1 en P1, Opus llega al {pct(s["lax"]["opus"])}
      y Sol al {pct(s["lax"]["sol"])} ({s["laxTest"]["wins"]} / {s["laxTest"]["losses"]}, {p_text(s["laxTest"]["p"])}).
      {cost_text}
    </div>
{chart_panel('hpoopus', 'Tres modelos en raras, por dataset',
             'Cada fila es un dataset de HPO v2 y cada punto, un modelo. Mismo prompt y juez (Gemini 2.5 Pro).',
             [legend_dot(model_color(data, 'terra56'), 'Terra 5.6'), legend_dot(model_color(data, 'sol61'), 'gpt-6.1-sol'),
              legend_dot(model_color(data, 'opus5'), 'Claude Opus 5')], [METRIC_TABS])}
    <div class="table-scroll">
    <table class="num">
      <thead><tr><th>Dataset</th><th>Casos</th><th>R@1 Terra</th><th>R@1 Sol</th><th>R@1 Opus</th><th>Sol frente a Opus</th><th>p</th>
        <th>R@5 Terra</th><th>R@5 Sol</th><th>R@5 Opus</th></tr></thead>
      <tbody>
{rows}
      </tbody>
    </table>
    </div>
    <p class="note">McNemar exacto sobre los mismos casos, gold v2 (con gen o sin gen). DDD y RAMEDIS no se han pasado por Opus por coste
      (unos 6,7 c$ por caso). Juez de las listas de Opus: {num(s["judgeCost"], 2)} $.</p>
  </div>
'''


def hpo_sermas_section(data):
    s = data.get('hpoSermas')
    if not s:
        return ''
    labels = {'terra': 'Terra 5.6', 'sol': 'gpt-6.1-sol'}
    prompt_rows = '\n'.join(
        f'<tr><td>{labels[m]}</td><td>{pct(r["classic"]["r1"])}</td><td>{pct(r["sermas"]["r1"])}</td><td>{r["r1"]["wins"]} / {r["r1"]["losses"]}</td>'
        f'<td>{p_value(r["r1"]["p"])}</td><td>{pct(r["classic"]["r5"])}</td><td>{pct(r["sermas"]["r5"])}</td><td>{r["r5"]["wins"]} / {r["r5"]["losses"]}</td>'
        f'<td>{p_value(r["r5"]["p"])}</td></tr>' for m, r in s['prompt'].items())
    names = {'classic': 'DxGPT (<code>juanjo_classic_v2</code>)', 'sermas': f'sermas (<code>{SERMAS_PROMPT}</code>)'}
    versus = '\n'.join(
        f'<tr><td>{names[kind]}</td><td>{pct(s["prompt"]["sol"][kind]["r1"])}</td><td>{pct(s["prompt"]["terra"][kind]["r1"])}</td>'
        f'<td>{t["r1"]["wins"]} / {t["r1"]["losses"]}</td><td>{p_value(t["r1"]["p"])}</td>'
        f'<td>{pct(s["prompt"]["sol"][kind]["r5"])}</td><td>{pct(s["prompt"]["terra"][kind]["r5"])}</td>'
        f'<td>{t["r5"]["wins"]} / {t["r5"]["losses"]}</td><td>{p_value(t["r5"]["p"])}</td></tr>'
        for kind, t in (('classic', s['solTerra']['juanjo_classic_v2']), ('sermas', s['solTerra'][SERMAS_PROMPT])))
    list_rows = '\n'.join(
        f'<tr><td>{labels[m]}</td><td>{num(v["options"])}</td><td>{v["under5"]} %</td><td>{num(v["latency"])} s</td><td>{cents(v["cost"])}</td></tr>'
        for m, v in s['lists'].items())
    sermas = s['solTerra'][SERMAS_PROMPT]['r1']
    sol, terra = s['prompt']['sol']['sermas'], s['prompt']['terra']['sermas']
    verdict = (f'Con el prompt de sermas, Sol acierta en primer lugar el {pct(sol["r1"])} de los casos y Terra el {pct(terra["r1"])} '
               f'({sermas["wins"]} casos que solo acierta Sol frente a {sermas["losses"]} que solo acierta Terra, {p_text(sermas["p"])}).')
    if sermas['p'] < 0.05 and sermas['wins'] > sermas['losses']:
        lists = s['lists']
        verdict += (f' <strong>Para sermas, Sol:</strong> gana con los dos prompts, cuesta menos por caso ({cents(lists["sol"]["cost"])} frente a '
                    f'{cents(lists["terra"]["cost"])}) y sus {num(lists["sol"]["latency"])} s de mediana caben de sobra en App Service, que corta a los 230 s.')
    datasets = s['datasets'][0] if len(s['datasets']) == 1 else ', '.join(s['datasets'][:-1]) + ' y ' + s['datasets'][-1]
    return f'''
  <div class="section">
    <div class="section-title">Prompt de sermas (raras) · Sol frente a Terra</div>
    <div class="callout callout-info">
      sermas es la versión de DxGPT solo para enfermedades raras, desplegada en App Service. Su prompt es el de DxGPT con tres cambios:
      «specialized in rare diseases», «rare disease diagnoses» y «description of the rare disease». Para elegir modelo se generan listas
      nuevas de Sol y Terra con ese prompt en {datasets} ({thousands(s["n"])} casos de HPO v2), y se comparan con las
      listas del prompt de DxGPT en los mismos casos. Los dos prompts los puntúa el mismo juez, Gemini 3.8 Flash. {verdict}
    </div>
{chart_panel('sermas', 'Sol frente a Terra, por dataset',
             'Cada fila es un dataset y la línea une los dos modelos. Mismos casos y juez (Gemini 3.8 Flash) con los dos prompts.',
             [legend_dot(model_color(data, 'terra56'), 'Terra 5.6'), legend_dot(model_color(data, 'sol61'), 'gpt-6.1-sol')],
             [('ptabs', [('sermas', 'Prompt de sermas'), ('classic', 'Prompt de DxGPT')]), METRIC_TABS])}
    <h3>Sol frente a Terra con cada prompt</h3>
    <div class="table-scroll">
    <table class="num">
      <thead><tr><th>Prompt</th><th>R@1 Sol</th><th>R@1 Terra</th><th>Gana / pierde</th><th>p</th>
        <th>R@5 Sol</th><th>R@5 Terra</th><th>Gana / pierde</th><th>p</th></tr></thead>
      <tbody>
{versus}
      </tbody>
    </table>
    </div>
    <h3>¿Cambia algo el prompt de raras?</h3>
    <div class="table-scroll">
    <table class="num">
      <thead><tr><th>Modelo</th><th>R@1 DxGPT</th><th>R@1 sermas</th><th>Gana / pierde</th><th>p</th>
        <th>R@5 DxGPT</th><th>R@5 sermas</th><th>Gana / pierde</th><th>p</th></tr></thead>
      <tbody>
{prompt_rows}
      </tbody>
    </table>
    </div>
    <div class="table-scroll">
    <table class="num">
      <thead><tr><th>Listas con el prompt de sermas</th><th>Opciones (mediana)</th><th>Casos con menos de 5</th><th>Latencia (mediana)</th><th>Coste por caso</th></tr></thead>
      <tbody>
{list_rows}
      </tbody>
    </table>
    </div>
    <p class="note">McNemar exacto sobre los mismos casos, gold v2 (con gen o sin gen). Las listas de Terra con el prompt de DxGPT son las de julio
      y las de Sol las de octubre; las de sermas son de hoy. Parte de la diferencia entre prompts puede ser la variación normal entre ejecuciones
      (ver «Variabilidad entre ejecuciones»).</p>
  </div>
'''


def n5_section(data):
    runs = data.get('n5')
    if not runs:
        return ''
    head = ''.join(f'<th>{r["name"]}: «N»</th><th>«5»</th><th>Gana / pierde</th><th>p</th>' for r in runs)
    rows = []
    for k in ('r1', 'r5'):
        for key, label, _ in REAL_SPLIT:
            cells = ''.join(f'<td>{pct(g["base"][k])}</td><td>{pct(g["five"][k])}</td>'
                            f'<td>{g[k]["wins"]} / {g[k]["losses"]}</td><td>{p_value(g[k]["p"])}</td>'
                            for g in (r['groups'][key] for r in runs))
            rows.append(f'<tr><td>R@{k[1]} · {label}</td><td>{runs[0]["groups"][key]["n"]}</td>{cells}</tr>')
    cost_rows = '\n'.join(
        f'<tr><td><span class="dot" style="background:{r["color"]}"></span> {r["name"]}</td><td>{label}</td><td>{num(v["options"])}</td>'
        f'<td>{v["under5"]} %</td><td>{cents(v["cost"])}</td><td>{num(v["latency"])} s</td></tr>'
        for r in runs for label, v in (('«N»', r['n']), ('«5»', r['five'])))
    significant = [r['name'] for r in runs for key in ('realcases', 'realRare', 'realCommon', 'total') for k in ('r1', 'r5')
                   if r['groups'][key][k]['p'] < 0.05]
    real = {r['name']: r['groups']['realcases'] for r in runs}
    return f'''
  <div class="section">
    <div class="section-title">Pedir exactamente 5 diagnósticos · {" y ".join(r["name"] for r in runs)}</div>
    <div class="callout callout-info">
      El prompt usado hasta ahora, igual que el de producción, dice «generate N possible diagnoses» y deja que el modelo decida cuántos da: Terra 5.6
      da menos de 5 en la mitad de los casos, Gemini 3.1 Pro casi siempre 3 y Claude Opus 5 siempre 10, y eso afecta a R@5. Con el pipeline
      anterior, pedir 5 restaba precisión. Aquí se repite con el mismo modelo, casos y juez, cambiando solo «N» por «5»
      (<code>{N5_PROMPT}.txt</code>). En casos reales, R@1 pasa de {"; ".join(f"{pct(g['base']['r1'])} a {pct(g['five']['r1'])} ({k})" for k, g in real.items())}.
      <strong>{"Ninguna diferencia es significativa: pedir 5 no resta precisión." if not significant else "Hay diferencias significativas en " + ", ".join(dict.fromkeys(significant)) + "."}</strong>
      <br><strong>Decidido el 30-oct-2026: producción pide 5.</strong> Cambiado en los dos prompts de diagnóstico de
      <code>Server/assets/prompts.js</code> (<code>withoutDiseases</code>, «generate 5 possible diagnoses», y <code>withDiseases</code>,
      «generate 5 more»), desplegado en la v0.00196. Para medir lo mismo que producción, las próximas
      ejecuciones oficiales del benchmark usarán <code>{N5_PROMPT}</code>.
    </div>
{chart_panel('n5', '«N» frente a «5», mismo modelo y casos',
             'Punto hueco: el prompt que deja «N» al modelo; punto lleno: el que pide 5. Si apenas se mueven, pedir 5 no resta precisión.',
             [legend_dot('#475569', 'Prompt «N»', True), legend_dot('#475569', 'Prompt «5»')], [METRIC_TABS])}
    <div class="table-scroll">
    <table class="num">
      <thead><tr><th>Grupo</th><th>Casos</th>{head}</tr></thead>
      <tbody>
{chr(10).join(rows)}
      </tbody>
    </table>
    </div>
    <div class="table-scroll">
    <table class="num">
      <thead><tr><th>Modelo</th><th>Prompt</th><th>Opciones (mediana)</th><th>Casos con menos de 5</th><th>Coste por caso</th><th>Latencia (mediana)</th></tr></thead>
      <tbody>
{cost_rows}
      </tbody>
    </table>
    </div>
    <p class="note">McNemar exacto de «5» frente a «N» sobre los mismos casos. Una variación de este tamaño entra en lo que cambia un modelo
      al repetir la misma ejecución (ver «Variabilidad entre ejecuciones»).</p>
  </div>
'''


def medreamm_section(data):
    s = data.get('medreamm')
    if not s:
        return ''
    arm = {a['key']: a for a in s['arms']}
    pair = {(p['a'], p['b']): p for p in s['pairs']}
    st, tn = pair[('sol5', 'terra5')], pair[('terra5', 'terraN')]
    rows = '\n'.join(
        f'<tr><td>{a["name"]}</td><td>{pct(a["r1"])}</td><td>{pct(a["r3"])}</td><td>{pct(a["r5"])}</td>'
        f'<td>{num(a["latency"])} s</td><td>{num(a["p95"])} s</td></tr>' for a in s['arms'])
    names = {a['key']: a['name'] for a in s['arms']}
    pair_rows = [f'<tr><td>{names[p["a"]]} frente a {names[p["b"]]}</td><td>{p["n"]}</td>'
                 f'<td>{p["r1"]["wins"]} / {p["r1"]["losses"]}</td><td>{p_value(p["r1"]["p"])}</td>'
                 f'<td>{p["r5"]["wins"]} / {p["r5"]["losses"]}</td><td>{p_value(p["r5"]["p"])}</td></tr>' for p in s['pairs']]
    nested = s.get('nested')
    astra = ''
    if nested:
        pair_rows.append(f'<tr><td>{names["sol5"]} frente a Astra (8-sep)</td><td>{nested["n"]}</td>'
                         f'<td>{nested["r1"]["wins"]} / {nested["r1"]["losses"]}</td><td>{p_value(nested["r1"]["p"])}</td>'
                         f'<td>{nested["r5"]["wins"]} / {nested["r5"]["losses"]}</td><td>{p_value(nested["r5"]["p"])}</td></tr>')
        astra = (f' En los {nested["n"]} casos del piloto anterior, Sol acierta en P1 el {pct(nested["sol5"]["r1"], 0)}, lo mismo que Astra'
                 f' ({pct(nested["astra"]["r1"], 0)}, que tardaba 55 s por caso), y Terra «5» el {pct(nested["terra5"]["r1"], 0)}.')
    adv = s.get('advanced')
    adv_block = ''
    if adv:
        pr = adv['pairs']
        fs = pr['fable_adv|sol5']
        same = pr.get('fable_adv|sol_adv')
        cost = adv['cost']
        adv_names = [('opus_adv', 'Claude Opus 5.6, análisis en profundidad (23-dic)', f'{num(cost["opus_adv"]["perCase"] * 100, 1)} c$'),
                     ('astra_adv', 'gpt-6.3-astra, análisis en profundidad (17-dic)', f'{num(cost["astra_adv"]["perCase"] * 100, 1)} c$'),
                     ('fable_adv', 'Claude Fable 5.2, análisis en profundidad (12-nov)', f'{num(cost["fable_adv"]["perCase"] * 100, 1)} c$'),
                     ('sol_opus', 'gpt-6.1-sol, pasada de Opus 5.6 (23-dic)', f'{num(cost["sol_opus"]["perCase"] * 100, 1)} c$'),
                     ('sol_astra', 'gpt-6.1-sol, pasada de Astra (17-dic)', f'{num(cost["sol_astra"]["perCase"] * 100, 1)} c$'),
                     ('sol_adv', 'gpt-6.1-sol, pasada de Fable (12-nov)', f'{num(cost["sol_adv"]["perCase"] * 100, 1)} c$'),
                     ('sol5', 'gpt-6.1-sol (3-nov)', '—')]
        adv_rows = '\n'.join(
            f'<tr><td>{name}</td><td>{pct(adv[key]["r1"])}</td><td>{pct(adv[key]["r3"])}</td><td>{pct(adv[key]["r5"])}</td>'
            f'<td>{num(adv[key]["avgPos"], 3)}</td><td>{per_case}</td></tr>'
            for key, name, per_case in adv_names if key in adv)
        same_text = (f' Frente al Sol de la misma pasada, {same["r1"]["wins"]} / {same["r1"]["losses"]} en P1 ({p_text(same["r1"]["p"])})'
                     f' y {same["r5"]["wins"]} / {same["r5"]["losses"]} en R@5 ({p_text(same["r5"]["p"])}).'
                     if same else ' El Sol de la misma pasada aún no está puntuado.')
        astra_text = ''
        af, asol = pr.get('astra_adv|fable_adv'), pr.get('astra_adv|sol_astra')
        aw = adv.get('astraWait')
        if af and asol and aw:
            astra_text = f'''
    <div class="callout callout-info">
      <strong>gpt-6.3-astra en lugar de Fable (17-dic).</strong> Mismo flujo y mismos casos con una copia de <code>develop</code>
      (v0.00207) en la que el análisis en profundidad llama al despliegue <code>gpt-6.3-astra</code> de <code>dxgptbot</code>
      (GlobalStandard), con el mismo prompt, las mismas imágenes y esfuerzo <code>low</code>. <strong>Empata con Fable:</strong>
      {pct(adv["astra_adv"]["r1"])} frente a {pct(adv["fable_adv"]["r1"])} en P1 ({af["r1"]["wins"]} / {af["r1"]["losses"]},
      {p_text(af["r1"]["p"])}) y {pct(adv["astra_adv"]["r5"])} frente a {pct(adv["fable_adv"]["r5"])} en R@5
      ({af["r5"]["wins"]} / {af["r5"]["losses"]}, {p_text(af["r5"]["p"])}). Frente al Sol de su pasada,
      {asol["r1"]["wins"]} / {asol["r1"]["losses"]} en P1 ({p_text(asol["r1"]["p"])}): la misma ventaja que Fable.
      <strong>Cuesta {num(cost["astra_adv"]["perCase"] * 100, 1)} c$ por caso frente a {num(cost["fable_adv"]["perCase"] * 100, 1)} c$
      de Fable</strong>, con el mismo precio por token: cuenta las imágenes con unos 2.150 tokens de entrada por caso, frente a
      unos 4.400 de Fable, y escribe menos (unos 1.030 de salida frente a 1.670). Tarda más: mediana {num(aw["median"], 1)} s, p95 {num(aw["p95"], 1)} s y máximo {num(aw["max"], 1)} s.
      3 de 242 llamadas recibieron un 429 de Azure con cuatro procesos a la vez y se repitieron; 6 casos que el filtro previo de
      <code>develop</code> tomó por faltos de datos se repitieron con el diagnóstico forzado, para que Astra recibiera lo mismo que Fable.
      Respuestas: <code>bench/multimodal_beta/outputs/{MEDREAMM_ASTRA_ADV_RUN}</code>.
      <br><strong>Conclusión: Astra no sustituye a Fable.</strong> Astra solo empata con Fable cuando el caso trae imágenes; sin imágenes
      (<code>narrative_v2</code>, más abajo) acierta lo mismo que gpt-6.1-sol, unos 12 puntos menos que Fable en P1.
    </div>'''
        opus_text = ''
        of, osol = pr.get('opus_adv|fable_adv'), pr.get('opus_adv|sol_opus')
        ow = adv.get('opusWait')
        if of and osol and ow:
            lx = adv['lax']
            opus_text = f'''
    <div class="callout callout-info">
      <strong>Claude Opus 5.6 en lugar de Fable (23-dic).</strong> Mismo flujo y mismos casos con una copia de <code>develop</code>
      (v0.00209) y el despliegue <code>claude-opus-5-6</code> de <code>dxgptbot</code>. <strong>Empata con Fable:</strong>
      {pct(adv["opus_adv"]["r1"])} frente a {pct(adv["fable_adv"]["r1"])} en P1 ({of["r1"]["wins"]} / {of["r1"]["losses"]},
      {p_text(of["r1"]["p"])}) y {pct(adv["opus_adv"]["r5"])} frente a {pct(adv["fable_adv"]["r5"])} en R@5
      ({of["r5"]["wins"]} / {of["r5"]["losses"]}, {p_text(of["r5"]["p"])}). Si valen también los diagnósticos emparentados,
      {pct(lx["opus_adv"]["r1"])} frente a {pct(lx["fable_adv"]["r1"])} en P1. Frente al Sol de su pasada,
      {osol["r1"]["wins"]} / {osol["r1"]["losses"]} en P1 ({p_text(osol["r1"]["p"])}).
      <strong>Cuesta {num(cost["opus_adv"]["perCase"] * 100, 1)} c$ por caso frente a {num(cost["fable_adv"]["perCase"] * 100, 1)} c$
      de Fable:</strong> la mitad por token y los mismos tokens de entrada (unos 4.400), pero escribe un 32 % más (unos 2.210 de
      salida frente a 1.670). Tarda casi lo mismo: mediana {num(ow["median"], 1)} s, p95 {num(ow["p95"], 1)} s y máximo
      {num(ow["max"], 1)} s. Ninguna llamada falló. Los 6 casos que el filtro previo toma por faltos de datos se repitieron con el
      diagnóstico forzado, como con Astra. Respuestas: <code>bench/multimodal_beta/outputs/{MEDREAMM_OPUS_ADV_RUN}</code>.
      <br><strong>Conclusión: Opus 5.6 puede sustituir a Fable en el análisis en profundidad</strong>, con imágenes y con solo
      texto (<code>narrative_v2</code>, más abajo).
    </div>'''
        adv_block = f'''
    <h3>Análisis en profundidad con imágenes: Claude Fable 5.2 (12-nov), gpt-6.3-astra (17-dic) y Claude Opus 5.6 (23-dic)</h3>
    <div class="callout callout-info">
      Los mismos {adv["n"]} casos por el Server local como en la web: primero <code>/medical/analyze</code> con Sol, que sube las
      imágenes, y después <code>/diagnose</code> con el análisis en profundidad (<code>advanced</code>), con la misma subida y el texto que manda la web
      (el anonimizado en {adv["anonymized"]} casos en que Sol encontró datos personales). En {adv["skipped"]} casos Sol no devolvió
      lista, la web no ofrece el análisis en profundidad y cuentan como fallo en los dos brazos. Evaluador V5, gold = diagnóstico principal.
      <strong>Fable acierta en P1 el {pct(adv["fable_adv"]["r1"])} frente al {pct(adv["sol5"]["r1"])} de Sol del 3-nov</strong>
      ({fs["r1"]["wins"]} / {fs["r1"]["losses"]}, {p_text(fs["r1"]["p"])}); en R@5, {pct(adv["fable_adv"]["r5"])} frente a
      {pct(adv["sol5"]["r5"])} ({fs["r5"]["wins"]} / {fs["r5"]["losses"]}, {p_text(fs["r5"]["p"])}).{same_text}
      Espera del análisis en profundidad: mediana {num(adv["wait"]["median"], 1)} s, p95 {num(adv["wait"]["p95"], 1)} s y máximo
      {num(adv["wait"]["max"], 1)} s. Coste real de la pasada: {num(cost["fable_adv"]["total"], 1)} $ de Fable y
      {num(cost["sol_adv"]["total"], 1)} $ de Sol; juez ≈ {num(adv["judgeCost"], 2)} $.
      Respuestas: <code>bench/multimodal_beta/outputs/{MEDREAMM_ADV_RUN}</code>; conversión: <code>medreamm_advanced_to_v5.py</code>.
    </div>{astra_text}{opus_text}
    <div class="table-scroll">
    <table class="num">
      <thead><tr><th>Listas</th><th>R@1</th><th>R@3</th><th>R@5</th><th>Pos. media</th><th>Coste por caso</th></tr></thead>
      <tbody>
{adv_rows}
      </tbody>
    </table>
    </div>'''
    v5 = s.get('v5')
    v5_block = ''
    if v5:
        v5_rows = '\n'.join(
            f'<tr><td>{arm[key]["name"]}</td><td>{pct(v5[key]["r1"])}</td><td>{pct(v5[key]["r3"])}</td><td>{pct(v5[key]["r5"])}</td>'
            f'<td>{num(v5[key]["avgPos"], 3)}</td><td>{pct(arm[key]["r1"])}</td><td>{pct(arm[key]["r5"])}</td>'
            f'<td>{v5["vsV4"][key]["wins"]} / {v5["vsV4"][key]["losses"]} ({p_text(v5["vsV4"][key]["p"])})</td></tr>'
            for key in ('sol5', 'terra5'))
        v5_block = f'''
    <div class="callout callout-info">
      <strong>Con el evaluador V5 (11-nov)</strong>, el mismo que el resto de este informe: las mismas listas, labeler, SNOMED
      idéntico y juez Gemini 3.8 Flash con <code>graded_v3</code>; el gold sigue siendo el diagnóstico principal.
      <strong>Sol acierta en P1 el {pct(v5["sol5"]["r1"])} y Terra el {pct(v5["terra5"]["r1"])}</strong>
      ({v5["r1"]["wins"]} / {v5["r1"]["losses"]}, {p_text(v5["r1"]["p"])}); en R@5, {pct(v5["sol5"]["r5"])} frente a
      {pct(v5["terra5"]["r5"])} ({v5["r5"]["wins"]} / {v5["r5"]["losses"]}, {p_text(v5["r5"]["p"])}). Juez: ≈ {num(v5["judgeCost"], 2)} $.
      Conversión de las respuestas: <code>medreamm_to_v5.py</code>.
    </div>
    <div class="table-scroll">
    <table class="num">
      <thead><tr><th>Listas</th><th>R@1 V5</th><th>R@3 V5</th><th>R@5 V5</th><th>Pos. media V5</th><th>R@1 V4</th><th>R@5 V4</th>
        <th>V5 frente a V4 (R@1)</th></tr></thead>
      <tbody>
{v5_rows}
      </tbody>
    </table>
    </div>
    <h3>Evaluación original (evaluador V4, 3-nov)</h3>'''
    return f'''
  <div class="section">
    <div class="section-title">Con imágenes · MedReaMM: Fable 5.2 y gpt-6.3-astra (análisis en profundidad), gpt-6.1-sol y Terra 5.6</div>{adv_block}{v5_block}
    <div class="callout callout-info">
      {s["n"]} casos de MedReaMM con texto e imágenes, gold ICD-11 del propio dataset y el evaluador estricto de V4 (juez Gemini 2.5 Pro),
      no el de <code>narrative_v2</code>: estas cifras no se comparan con las de arriba. Las dos ejecuciones del 3-nov pasan por el Server en
      local con el código de la v0.00196 (prompt «5» y frase de imagen) y solo cambia el modelo. En producción el camino de visión usa
      siempre el modelo por defecto, así que para que Sol recibiera las imágenes hizo falta un cambio solo de prueba.
      <strong>Sol acierta en P1 el {pct(arm["sol5"]["r1"])} y Terra el {pct(arm["terra5"]["r1"])}</strong>
      ({st["r1"]["wins"]} / {st["r1"]["losses"]}, {p_text(st["r1"]["p"])}); en R@5, {pct(arm["sol5"]["r5"])} frente a {pct(arm["terra5"]["r5"])}
      ({st["r5"]["wins"]} / {st["r5"]["losses"]}, {p_text(st["r5"]["p"])}).{astra}
      Pedir 5 tampoco resta con imágenes: Terra «5» frente a la «N» del 24-sep, {tn["r1"]["wins"]} / {tn["r1"]["losses"]} en R@1
      ({p_text(tn["r1"]["p"])}).
      Latencia de todo el flujo: mediana {num(arm["sol5"]["latency"])} s con Sol y {num(arm["terra5"]["latency"])} s con Terra, p95
      {num(arm["sol5"]["p95"])} s y {num(arm["terra5"]["p95"])} s. Los dos pasan de los 30 s de SWA en la cola, así que Sol en producción
      necesita la misma ruta asíncrona que Terra (<code>isLongDiagnoseModel</code>).
    </div>
{chart_panel('medreamm', 'MedReaMM con texto e imágenes, mismo Server y casos',
             f'{s["n"]} casos. Mismo código de Server, mismo evaluador; solo cambia el modelo.',
             [legend_dot(s['colors']['terra5'], 'Terra 5.6 «5»'), legend_dot(s['colors']['sol5'], 'gpt-6.1-sol «5»')], [])}
    <div class="table-scroll">
    <table class="num">
      <thead><tr><th>Brazo</th><th>R@1</th><th>R@3</th><th>R@5</th><th>Latencia (mediana)</th><th>p95</th></tr></thead>
      <tbody>
{rows}
      </tbody>
    </table>
    </div>
    <div class="table-scroll">
    <table class="num">
      <thead><tr><th>Comparación</th><th>Casos</th><th>R@1 gana / pierde</th><th>p</th><th>R@5 gana / pierde</th><th>p</th></tr></thead>
      <tbody>
{chr(10).join(pair_rows)}
      </tbody>
    </table>
    </div>
    <p class="note">McNemar exacto sobre los mismos casos. La Terra «N» es del 24-sep, con el código de entonces; la diferencia con ella mezcla
      el cambio a «5» con otros cambios del Server y con la variación entre ejecuciones. Astra es del piloto de 100 del 8-sep. Las 3 listas
      vacías de cada brazo son los mismos casos, que el filtro clínico previo no deja pasar al diagnóstico. Detalle en
      <code>bench/multimodal_beta/RESULTS.md</code>.</p>
  </div>
'''


def baseline_section(data):
    s = data.get('baseline')
    if not s:
        return ''
    keys = ('realcases', 'realRare', 'realCommon', 'live', 'urg')
    rows = '\n'.join(
        f'<tr><td><span class="dot" style="background:{m["color"]}"></span> {m["name"]}</td>'
        + ''.join(f'<td>{pct(m["groups"][k]["r1"])}</td>' for k in keys)
        + f'<td>{pct(m["groups"]["realcases"]["r5"])}</td><td>{pct(m["groups"]["realcases"]["laxR5"])}</td>'
        + ''.join(f'<td>{pct(m["groups"][k]["r1"])}</td>' for k in ('exam', 'synth', 'total')) + '</tr>' for m in s['models'])
    vs_rows = '\n'.join(
        f'<tr><td>{m["name"]}</td><td>{m["vsTerra"]["wins"]} / {m["vsTerra"]["losses"]}</td><td>{num(m["vsTerra"]["net"])} pp</td>'
        f'<td>{p_value(m["vsTerra"]["p"])}</td></tr>' for m in s['models'] if m['id'] != BASELINE)
    cost_rows = '\n'.join(
        f'<tr><td>{m["name"]}</td><td>{num(m["options"], 0)}</td><td>{num(m["latency"])} s</td><td>{cents(m["genCost"])}</td>'
        f'<td>{num(m["judgeCost"], 2)} $</td><td>{pct(m["prompt"]["n5"])}</td><td>{pct(m["prompt"]["classic"])}</td>'
        f'<td>{m["prompt"]["test"]["wins"]} / {m["prompt"]["test"]["losses"]}</td><td>{p_value(m["prompt"]["test"]["p"])}</td></tr>'
        for m in s['models'])
    top, second = s['models'][:2]
    tp, st = s['topPair'], s.get('solTerra')
    labels = {'realcases': f'Casos reales validados ({s["n"]})', 'realRare': f'Raras ({s["rare"]})', 'realCommon': f'No raras ({s["common"]})',
              'live': f'<code>live</code> ({s["live"]})', 'urg': f'<code>urg</code> ({s["urg"]})'}
    sol_rows = '\n'.join(
        f'<tr><td>{labels[k]}</td><td>{pct(st[k]["a"])}</td><td>{pct(st[k]["b"])}</td><td>{st[k]["wins"]} / {st[k]["losses"]}</td>'
        f'<td>{p_value(st[k]["p"])}</td></tr>' for k in labels) if st else ''
    sol_lead = ('<strong>gpt-6.1-sol supera a Terra 5.6</strong>' if st and st['realcases']['p'] < 0.05
                else 'gpt-6.1-sol no se separa de forma significativa de Terra 5.6')
    sol_text = (f' Con las dos ejecuciones de cada uno, {sol_lead}: {pct(st["realcases"]["a"])} frente a '
                f'{pct(st["realcases"]["b"])} en casos reales ({p_text(st["realcases"]["p"])}): {pct(st["realRare"]["a"])} frente a '
                f'{pct(st["realRare"]["b"])} en raras ({p_text(st["realRare"]["p"])}) y {pct(st["realCommon"]["a"])} frente a '
                f'{pct(st["realCommon"]["b"])} en no raras ({p_text(st["realCommon"]["p"])}). Por bloques: '
                f'{pct(st["live"]["a"])} frente a {pct(st["live"]["b"])} en los case reports (<code>live</code>, {p_text(st["live"]["p"])}) y '
                f'{pct(st["urg"]["a"])} frente a {pct(st["urg"]["b"])} en urgencias ({p_text(st["urg"]["p"])}).') if st else (
                ' Faltan las segundas ejecuciones de Sol y Terra 5.6 para compararlos con la prueba pareada.')
    prompt_p = min(m['prompt']['test']['p'] for m in s['models'])
    judge = sum(m['judgeCost'] for m in s['models']) + s.get('rerunCost', 0)
    failed = sum(m['judgeFailed'] for m in s['models'])
    gap = 'sin diferencia significativa entre ellos' if tp['p'] >= 0.05 else 'con diferencia significativa entre ellos'
    pending_text = (f'{s["pending"]} casos de recambio aún sin validar no cuentan como reales; cuando David los valide, se vuelven a '
                    'puntuar las mismas listas.' if s['pending'] else
                    'Los 3 casos de recambio de la reserva ya están validados (6-nov): se volvieron a puntuar las mismas listas, salvo '
                    'la de <code>U-T675</code>, que se regeneró porque se le recortó una fuga.')
    prompt_text = ('En ningún modelo la diferencia es significativa' if prompt_p >= 0.05 else 'Hay diferencia significativa en '
                   + ', '.join(m['name'] for m in s['models'] if m['prompt']['test']['p'] < 0.05))
    return f'''
  <div class="section">
    <div class="section-title"><code>narrative_v2</code> v0.2 · línea base oficial</div>
    <div class="callout callout-info">
      Los seis modelos generan listas nuevas sobre los textos finales de la v0.2 con el prompt «5», el de producción desde la
      v0.00196, y las puntúa Gemini 3.8 Flash con <code>graded_v3</code>. La cifra principal es <strong>R@1 estricta en los {s["n"]}
      casos reales validados por David</strong> ({s["live"]} <code>live</code> y {s["urg"]} <code>urg</code>; {s["rare"]} raras y
      {s["common"]} no raras). {pending_text}
      <br><strong>{top["name"]} y {second["name"]} quedan arriba</strong>, {pct(top["groups"]["realcases"]["r1"])} y
      {pct(second["groups"]["realcases"]["r1"])}, {gap} ({tp["wins"]} / {tp["losses"]} casos, {p_text(tp["p"])}).{sol_text}
      Las cifras son más bajas que las provisionales de más abajo, que puntuaban las listas antiguas en 164 casos. Ahora entran
      los casos de la reserva, los que tenían la fuga recortada llevan listas hechas con el texto limpio, y todas las listas son
      nuevas: en los casos cuyo texto no cambió, las del prompt «5» aciertan algo menos que las antiguas en
      {sum(1 for m in s["models"] if m["prompt"]["n5"] < m["prompt"]["classic"])} de los {len(s["models"])} modelos (tabla del final).
    </div>
    <div class="table-scroll">
    <table class="num">
      <thead><tr><th>Modelo</th><th>R@1 reales</th><th>R@1 raras</th><th>R@1 no raras</th><th>R@1 <code>live</code></th>
        <th>R@1 <code>urg</code></th><th>R@5 reales</th><th>R@5 laxa reales</th><th>R@1 <code>exam</code></th>
        <th>R@1 <code>synth</code></th><th>R@1 total ({s["total"]})</th></tr></thead>
      <tbody>
{rows}
      </tbody>
    </table>
    </div>
    <h3>Frente a Terra 5.6, el modelo de producción (R@1 en casos reales)</h3>
    <div class="table-scroll">
    <table class="num">
      <thead><tr><th>Modelo</th><th>Gana / pierde</th><th>Neto</th><th>p</th></tr></thead>
      <tbody>
{vs_rows}
      </tbody>
    </table>
    </div>
    {f"""<h3>gpt-6.1-sol frente a Terra 5.6, dos ejecuciones de cada uno</h3>
    <div class="table-scroll">
    <table class="num">
      <thead><tr><th>Grupo</th><th>Sol</th><th>Terra 5.6</th><th>Gana / pierde</th><th>p</th></tr></thead>
      <tbody>
{sol_rows}
      </tbody>
    </table>
    </div>""" if st else ""}
    <h3>Coste, latencia y efecto del prompt «5»</h3>
    <div class="table-scroll">
    <table class="num">
      <thead><tr><th>Modelo</th><th>Opciones (mediana)</th><th>s/caso</th><th>Generación por caso</th><th>Juez</th>
        <th>R@1 «5»</th><th>R@1 clásico</th><th>Gana / pierde</th><th>p</th></tr></thead>
      <tbody>
{cost_rows}
      </tbody>
    </table>
    </div>
    <p class="note">«5» frente a clásico: R@1 en los {s["sameText"]} casos validados cuyo texto no cambió desde la v0.1, listas nuevas
      frente a las del prompt clásico, mismo gold y juez. {prompt_text} ({p_text(prompt_p)} como mínimo).
      Generación con los tokens de cada ejecución y los precios que constan (servidor de DxGPT y precio de lista de Anthropic);
      gpt-6.1-terra y Gemini 3.1 Pro no tienen precio registrado. Juez: ≈ {num(judge, 2)} $ las {len(s["models"]) + (2 if st else 0)}
      ejecuciones, {failed} llamadas fallidas. Dos ejecuciones: prueba de signos sobre los aciertos de cada caso; el resto, McNemar exacto.
      Ejecuciones: {", ".join(f'{m["name"]} <code>{m["run"]}</code>' for m in s["models"])}.</p>
  </div>
'''


def v02_section(data):
    s = data.get('v02')
    if not s:
        return ''
    by = {m['id']: m for m in s['models']}
    order = sorted(s['models'], key=lambda m: -m['groups']['realcases']['v02']['r1'])
    rows = '\n'.join(
        f'<tr><td><span class="dot" style="background:{m["color"]}"></span> {m["name"].replace(" low", "")}</td>'
        + ''.join(f'<td>{pct(m["groups"][k]["v02"]["r1"])}</td>' for k in ('realcases', 'realRare', 'realCommon'))
        + f'<td>{pct(m["groups"]["realcases"]["v02"]["r5"])}</td><td>{pct(m["groups"]["noLeakCut"]["v02"]["r1"])}</td>'
        + f'<td>{pct(m["groups"]["realcases"]["v01"]["r1"])}</td>'
        + ''.join(f'<td>{pct(m["r1ByJudge"][j])}</td>' for j in ('pro', 'opus')) + '</tr>' for m in order)
    labels = {'realcases': f'Casos reales validados ({s["n"]})', 'realRare': f'Raras ({s["rare"]})', 'realCommon': f'No raras ({s["common"]})',
              'noLeakCut': f'Sin los {s["leakCut"]} con la fuga recortada ({s["n"] - s["leakCut"]})'}
    st, n5 = s.get('solTerra'), s.get('solTerraN5')
    sol_rows = '\n'.join(
        f'<tr><td>{labels[k]}</td><td>{pct(st[k]["a"])}</td><td>{pct(st[k]["b"])}</td><td>{st[k]["wins"]} / {st[k]["losses"]}</td>'
        f'<td>{p_value(st[k]["p"])}</td>'
        + (f'<td>{pct(n5[k]["a"])}</td><td>{pct(n5[k]["b"])}</td><td>{n5[k]["wins"]} / {n5[k]["losses"]}</td><td>{p_value(n5[k]["p"])}</td>' if n5 else '')
        + '</tr>' for k in labels) if st else ''
    agree_rows = '\n'.join(
        f'<tr><td>{V02_JUDGES[pair.split("/")[0]]} / {V02_JUDGES[pair.split("/")[1]]}</td><td>{pct(a["sameP1"])}</td><td>{pct(a["same2"])}</td>'
        f'<td>{num(a["kappa2"], 2)}</td></tr>' for pair, a in s['agreement'].items())
    up = [m for m in s['models'] if m['groups']['realcases']['v02']['r1'] > m['groups']['realcases']['v01']['r1']]
    sig = [m['name'] for m in s['models'] if m['groups']['realcases']['r1']['p'] < 0.05]
    sol_text = (f' <strong>Sol sigue por delante de Terra 5.6</strong> con las dos ejecuciones de cada uno: {pct(st["realcases"]["a"])} frente a '
                f'{pct(st["realcases"]["b"])} en casos reales ({p_text(st["realcases"]["p"])}), {pct(st["realRare"]["a"])} frente a '
                f'{pct(st["realRare"]["b"])} en raras ({p_text(st["realRare"]["p"])}) y {pct(st["realCommon"]["a"])} frente a '
                f'{pct(st["realCommon"]["b"])} en no raras ({p_text(st["realCommon"]["p"])}).') if st else ''
    fa, fo = s['agreement']['flash/pro'], s['agreement']['flash/opus']
    return f'''
  <div class="section">
    <div class="section-title"><code>narrative_v2</code> v0.2 · primera puntuación con el gold validado (provisional)</div>
    <div class="callout callout-info">
      David validó los 210 casos reales y la tanda de reserva el 4-nov. Con sus decisiones sale la v0.2, que tiene
      {s["validated"]} casos reales validados y {s["pending"]} de recambio por validar. Aquí se puntúan con el gold nuevo las
      mismas listas de los seis modelos, con <code>graded_v3</code>, en los {s["n"]} casos validados que ya tenían lista
      ({s["rare"]} raras y {s["common"]} no raras). Los {s["validated"] - s["n"]} que vienen de la reserva aún no tienen lista.
      Corregir el gold sube el R@1 de {"todos los modelos" if len(up) == len(s["models"]) else f"{len(up)} de los {len(s['models'])} modelos"}, entre 1 y 4 puntos,
      {"sin diferencia significativa en ninguno" if not sig else "con diferencia significativa en " + ", ".join(sig)}, y no cambia el orden.{sol_text}
      <br>Es provisional: en {s["leakCut"]} casos se recortó la frase que daba el diagnóstico, y sus listas se hicieron con el texto anterior.
      Sin ellos, todos los modelos bajan unos 2–4 puntos. La línea base oficial, con listas nuevas para todos los casos, está en la primera sección.
    </div>
{chart_panel('v02', 'R@1 con el gold de la v0.1 y con el de la v0.2, mismas listas y casos',
             'Punto hueco: gold de la v0.1; punto lleno: gold validado de la v0.2. Juez Gemini 3.8 Flash con <code>graded_v3</code>.',
             [legend_dot('#475569', 'Gold v0.1', True), legend_dot('#475569', 'Gold v0.2')],
             [('tabs', [('realcases', 'Casos reales'), ('realRare', 'Raras'), ('realCommon', 'No raras')])])}
    <div class="table-scroll">
    <table class="num">
      <thead><tr><th>Modelo</th><th>R@1 reales</th><th>R@1 raras</th><th>R@1 no raras</th><th>R@5 reales</th>
        <th>R@1 sin recortados</th><th>R@1 con gold v0.1</th><th>R@1 con Pro</th><th>R@1 con Opus 5.5</th></tr></thead>
      <tbody>
{rows}
      </tbody>
    </table>
    </div>
    <h3>gpt-6.1-sol frente a Terra 5.6</h3>
    <div class="table-scroll">
    <table class="num">
      <thead><tr><th>Grupo</th><th>Sol, dos runs</th><th>Terra, dos runs</th><th>Gana / pierde</th><th>p</th>
        <th>Sol «5»</th><th>Terra «5»</th><th>Gana / pierde</th><th>p</th></tr></thead>
      <tbody>
{sol_rows}
      </tbody>
    </table>
    </div>
    <h3>Los tres jueces sobre las mismas listas</h3>
    <div class="table-scroll">
    <table class="num">
      <thead><tr><th>Jueces</th><th>Mismo acierto en P1</th><th>Mismo «¿es un 2?»</th><th>Kappa</th></tr></thead>
      <tbody>
{agree_rows}
      </tbody>
    </table>
    </div>
    <p class="note">Juez de referencia: Gemini 3.8 Flash. Con Flash, Opus 5.5 coincide en «¿es un 2?» en el {pct(fo["same2"])} de las opciones y Pro en
      el {pct(fa["same2"])}. Coste de esta puntuación: Flash ≈ {num(s["cost"]["flash"], 2)} $, Pro ≈ {num(s["cost"]["pro"], 2)} $ y Opus 5.5
      ≈ {num(s["cost"]["opus"], 2)} $ (Flash y Pro reutilizan las notas de los gold que no cambian). Dos runs: test de signos sobre los aciertos
      de cada caso en los dos runs de cada modelo. «5»: McNemar exacto. La hoja de la tarea 2 de David sale de estas notas.</p>
  </div>
'''


def effort_section(data):
    effort = data.get('effort')
    if not effort:
        return ''
    head = ''.join(f'<th>{e["name"]} low</th><th>medium</th><th>Gana / pierde</th><th>p</th>' for e in effort)
    rows = []
    for key, label, _ in REAL_SPLIT:
        cells = ''.join(f'<td>{pct(g["low"]["r1"])}</td><td>{pct(g["medium"]["r1"])}</td>'
                        f'<td>{g["r1"]["wins"]} / {g["r1"]["losses"]}</td><td>{p_value(g["r1"]["p"])}</td>'
                        for g in (e['groups'][key] for e in effort))
        rows.append(f'<tr><td>{label}</td><td>{effort[0]["groups"][key]["n"]}</td>{cells}</tr>')
    cost_rows = []
    for e in effort:
        for level in ('low', 'medium'):
            g = e['groups']['realcases'][level]
            cost_rows.append(
                f'<tr><td><span class="dot" style="background:{e["color"]}"></span> {e["name"]}</td><td><code>{level}</code></td>'
                f'<td>{pct(g["r1"])}</td><td>{pct(g["r5"])}</td><td>{cents(e[level]["genCost"])}</td>'
                f'<td>{num(e[level]["latency"])} s</td><td>{num(e[level]["options"], 0)}</td></tr>')
    tests = [e['groups'][key][k] for e in effort for key, *_ in REAL_SPLIT for k in ('r1', 'r5')]
    min_p = min(t['p'] for t in tests)
    extra = ', '.join(f'{e["name"]} +{num(100 * (e["medium"]["genCost"] / e["low"]["genCost"] - 1), 0)} %'
                      for e in effort if e['low']['genCost'] and e['medium']['genCost'])
    return f'''
  <div class="section">
    <div class="section-title">Esfuerzo de razonamiento <code>medium</code> · Terra 5.6 y gpt-6.1-sol</div>
    <div class="callout callout-info">
      Mismo prompt y mismos 300 casos; solo cambia <code>reasoning_effort</code> de <code>low</code> a <code>medium</code>.
      <strong>{"En ningún grupo la diferencia es significativa" if min_p >= 0.05 else "Algún grupo cambia de forma significativa"}</strong>
      (el p más bajo, en R@1 o R@5, es {p_value(min_p)}), igual que en <code>all_256_clean</code> con V4. Medium cuesta más por caso
      ({extra}) y tarda algo más. Se mantiene <code>low</code>.
    </div>
    <h3>R@1 estricta, <code>low</code> frente a <code>medium</code></h3>
    <div class="table-scroll">
    <table class="num">
      <thead><tr><th>Grupo</th><th>Casos</th>{head}</tr></thead>
      <tbody>
{chr(10).join(rows)}
      </tbody>
    </table>
    </div>
    <p class="note">Gana / pierde: casos que acierta <code>medium</code> y no <code>low</code>, y al revés; p de McNemar exacto sobre esos casos.</p>
    <h3>Casos reales, coste y latencia</h3>
    <div class="table-scroll">
    <table class="num">
      <thead><tr><th>Modelo</th><th>Esfuerzo</th><th>R@1</th><th>R@5</th><th>Coste por caso</th><th>Latencia mediana</th><th>Opciones (mediana)</th></tr></thead>
      <tbody>
{chr(10).join(cost_rows)}
      </tbody>
    </table>
    </div>
    <p class="note">Coste de generación con los tokens de cada run (los de razonamiento cuentan como salida) y los precios de
      <code>Server/services/costUtils.js</code>; no incluye el juez.</p>
  </div>
'''


def poc_section(data):
    poc = data.get('poc')
    if not poc or not poc['arms']:
        return ''

    def bar(value, color):
        return (f'<div class="bar-container"><div class="bar-track"><div class="bar-fill" style="width:{value}%;background:{color}"></div></div>'
                f'<span class="bar-label">{pct(value)}</span></div>')

    def test(t):
        return f'<td>{t["wins"]} / {t["losses"]}</td><td>{p_value(t["p"])}</td>' if t else '<td>—</td><td>—</td>'

    rows, length_rows = [], []
    for base, b in poc['bases'].items():
        arms = [a for a in poc['arms'] if a['base'] == base]
        if not arms:
            continue
        rows.append(f'<tr class="group-row"><td colspan="10">Sobre la lista de {b["name"]} low</td></tr>')
        length_rows.append(f'<tr class="group-row"><td colspan="8">Sobre la lista de {b["name"]} low</td></tr>')
        entries = [(f'<strong>{b["name"]} solo</strong>', b, None, '#94a3b8')] + [(a['label'], a, a, b['color']) for a in arms]
        for label, entry, arm, color in entries:
            g = entry['groups']
            rows.append(
                f'<tr><td>{label}</td><td>{bar(g["realcases"]["r1"], color)}</td>{test(arm and arm["vsBase"]["r1"])}'
                f'<td>{pct(g["realRare"]["r1"])}</td><td>{pct(g["realCommon"]["r1"])}</td><td>{pct(g["exam"]["r1"])}</td>'
                f'<td>{pct(g["realcases"]["r5"])}</td><td>{cents(entry["cost"])}</td><td>{num(entry["latency"], 0)} s</td></tr>')
            stage = (f'<td>{num(arm["stageCalls"], 0)}</td><td>{num(arm["stageCost"] * 1000, 1)} m$</td><td>{num(arm["stageP50"])} s</td>'
                     if arm and arm['stageCost'] is not None else '<td>—</td><td>—</td><td>—</td>')
            length_rows.append(f'<tr><td>{label}</td><td>{num(entry["options"], 0)}</td><td>{pct(entry["lengthHit"])}</td>'
                               f'{test(arm and arm["length"])}{stage}</tr>')

    arms = {a['arm']: a for a in poc['arms']}
    terra, sol = poc['bases'].get('terra56'), poc['bases'].get('sol61')
    on_terra = [a for a in poc['arms'] if a['base'] == 'terra56']
    on_sol = [a for a in poc['arms'] if a['base'] == 'sol61']
    panel = arms.get('arm_b_panel_terra_sol')
    lines = []
    if terra and on_terra:
        r1 = [a['groups']['realcases']['r1'] for a in on_terra]
        lines.append(f'Sobre Terra, la segunda etapa sube R@1 en casos reales de {pct(terra["groups"]["realcases"]["r1"])} a '
                     f'{pct(min(r1))}–{pct(max(r1))}.')
        if panel:
            lines.append(f'El panel Terra + Sol llega a {pct(panel["groups"]["realcases"]["r1"])} ({p_text(panel["vsBase"]["r1"]["p"])} '
                         f'frente a Terra) y sube las raras de {pct(terra["groups"]["realRare"]["r1"])} a {pct(panel["groups"]["realRare"]["r1"])}.')
    if sol:
        lines.append(f'Pero Sol solo ya da {pct(sol["groups"]["realcases"]["r1"])} ({pct(sol["groups"]["realRare"]["r1"])} en raras)'
                     + (f', y frente a Sol el panel gana {panel["vsSol"]["wins"]} casos y pierde {panel["vsSol"]["losses"]} '
                        f'({p_text(panel["vsSol"]["p"])}).' if panel else '.'))
    if on_sol:
        better = [a for a in on_sol if a['vsBase']['r1']['p'] < 0.05 and a['vsBase']['r1']['net'] > 0]
        best = max(on_sol, key=lambda a: a['groups']['realcases']['r1'])
        lines.append(('<strong>Sobre Sol, ningún brazo mejora de forma significativa</strong>' if not better else
                      '<strong>Sobre Sol, algún brazo mejora de forma significativa</strong>')
                     + f' (el mejor, {html.escape(best["label"])}, {pct(best["groups"]["realcases"]["r1"])}, {p_text(best["vsBase"]["r1"]["p"])}):'
                       ' lo que la capa añadía a Terra era subirla al nivel de Sol. La palanca grande es el modelo.')
    return f'''
  <div class="section">
    <div class="section-title">Capa agéntica · PoC offline sobre las listas de Terra y de Sol</div>
    <div class="callout callout-info">
      Una segunda etapa sobre la lista que ya dio el modelo, sin volver a generarla: <strong>A</strong>, el modelo relee el caso y
      revisa su lista; <strong>B</strong> y <strong>B2</strong>, un moderador consolida las listas de varios modelos; <strong>C</strong>,
      el modelo revisa su lista con HPO y PubMed (hasta el 30-jun-2026). Detalle en
      <a href="../bench/agentic_poc/README.md">bench/agentic_poc</a>.
      {" ".join(lines)}
      Una ejecución por brazo y gold sin validar: <strong>la decisión entre Sol solo y el panel espera a <code>narrative_v2</code> v0.2</strong>.
    </div>
    <h3>R@1 estricta por brazo</h3>
    <div class="table-scroll">
    <table class="num">
      <thead><tr><th>Run</th><th>R@1 casos reales</th><th>Gana / pierde frente a su base</th><th>p</th><th>Raras, casos reales</th>
        <th>No raras, casos reales</th><th><code>exam</code></th><th>R@5 casos reales</th><th>Coste por caso</th><th>Latencia aprox.</th></tr></thead>
      <tbody>
{chr(10).join(rows)}
      </tbody>
    </table>
    </div>
    <p class="note">Coste por caso: generación de todos los modelos que intervienen más la segunda etapa, con los precios de
      <code>costUtils.js</code>. B usa también Claude Opus 5, que no está en <code>costUtils.js</code>: sin coste. Latencia aproximada:
      el modelo más lento del panel (mediana) más las llamadas de la segunda etapa, una tras otra (mediana por llamada); en C, sin contar
      las búsquedas en PubMed. Tendría que ser una segunda fase asíncrona.</p>
    <h3>Control de longitud y coste de la segunda etapa</h3>
    <div class="table-scroll">
    <table class="num">
      <thead><tr><th>Run</th><th>Opciones (mediana)</th><th>Acierto dentro de la longitud de la base</th><th>Gana / pierde frente a su base</th><th>p</th>
        <th>Llamadas extra por caso</th><th>Coste 2.ª etapa por caso</th><th>Mediana por llamada</th></tr></thead>
      <tbody>
{chr(10).join(length_rows)}
      </tbody>
    </table>
    </div>
    <p class="note">Los brazos devuelven 5 opciones; si la base dio menos, R@5 podría subir solo por la longitud. Aquí un acierto cuenta
      solo dentro del número de opciones que dio la base en ese caso (casos reales, 210).</p>
  </div>
'''


def all256_table():
    return '\n'.join(f'<tr><td>{m}</td><td>{e}</td><td>{pct(a)}</td><td>{pct(b)}</td><td>{pct(c)}</td></tr>'
                     for m, e, a, b, c in ALL256)


def extra_section(data):
    """The 17 models added to the v0.2 baseline (11-nov-2026), ranked with the six of the baseline."""
    s, b = data.get('extra'), data.get('baseline')
    if not s or not b:
        return ''
    base = [{**m, 'added': '4/6-nov', 'vsSol': s['baselineVsSol'].get(m['id']), 'genCost': s['baselineCost'][m['id']][0],
             'costSource': s['baselineCost'][m['id']][1]} for m in b['models']]
    models = sorted(base + [{**m, 'added': EXTRA_ADDED.get(m['id'], '11-nov')} for m in s['models']],
                    key=lambda m: -m['groups']['realcases']['r1'])
    sol = next(m for m in models if m['id'] == 'sol61')

    def vs(m):
        v = m.get('vsSol')
        return '—' if not v else f'{v["wins"]} / {v["losses"]} ({p_text(v["p"])})'

    # Same blue ramp as the «Acierto por bloque» heat table, one scale for every percentage of this table
    ramp = ['#cde2fb', '#b7d3f6', '#9ec5f4', '#86b6ef', '#6da7ec', '#5598e7', '#3987e5', '#2a78d6', '#256abf', '#1c5cab', '#184f95']
    cols = [(k, 'r1') for k in ('realcases', 'realRare', 'realCommon', 'live', 'urg')] + [('realcases', 'r5'), ('exam', 'r1'), ('total', 'r1')]
    values = [m['groups'][k][r] for m in models for k, r in cols]
    lo, hi = min(values), max(values)

    def heat(v):
        idx = round((v - lo) / max(1, hi - lo) * (len(ramp) - 1))
        return f'<td style="background:{ramp[idx]};color:{"#ffffff" if idx >= 6 else "#0f172a"}">{pct(v)}</td>'

    def cost(m):
        if not m.get('genCost'):
            return '—'
        return ('≈ ' if m.get('costSource') == 'sample' else '') + cents(m['genCost'])

    rows = '\n'.join(
        f'<tr><td><span class="dot" style="background:{m["color"]}"></span> {m["name"]}{" <strong>(producción)</strong>" if m["id"] == "sol61" else ""}</td>'
        + ''.join(heat(m['groups'][k][r]) for k, r in cols)
        + f'<td>{num(m["latency"])} s</td><td>{cost(m)}</td><td>{vs(m)}</td><td>{m["added"]}</td></tr>'
        for m in models)
    ahead = [m for m in models if m.get('vsSol') and m['vsSol']['p'] < 0.05 and m['vsSol']['wins'] > m['vsSol']['losses']]
    ties = [m['name'] for m in models if m.get('vsSol') and m['vsSol']['p'] >= 0.05]
    behind = [m['name'] for m in models if m.get('vsSol') and m['vsSol']['p'] < 0.05 and m['vsSol']['wins'] < m['vsSol']['losses']]
    lead = ''
    if ahead:
        a = ahead[0]
        g, gs = a['groups'], sol['groups']
        ratio = f' y cuesta unas {round(a["genCost"] / sol["genCost"])} veces más por caso ({cents(a["genCost"])} frente a {cents(sol["genCost"])})' \
            if a.get('genCost') and sol.get('genCost') else ''
        others = [m['name'] for m in ahead[1:]]
        claim = (f'es el que más supera a gpt-6.1-sol; también lo supera de forma significativa {", ".join(others)}' if others
                 else 'es el único que supera a gpt-6.1-sol de forma significativa')
        lead = (f'<strong>{a["name"]} {claim}:</strong> '
                f'{pct(g["realcases"]["r1"])} frente a {pct(gs["realcases"]["r1"])} en casos reales '
                f'({a["vsSol"]["wins"]} / {a["vsSol"]["losses"]}, {p_text(a["vsSol"]["p"])}), con una ventaja parecida en '
                f'<code>live</code> (+{num(g["live"]["r1"] - gs["live"]["r1"])}) y en <code>urg</code> '
                f'(+{num(g["urg"]["r1"] - gs["urg"]["r1"])}). No se explica por contaminación: según Anthropic, su corte de '
                f'entrenamiento es junio de 2026, anterior a todos los casos <code>live</code> (julio–octubre), y los de urgencias '
                f'son confidenciales y nunca han estado en el repositorio. Tarda {num(a["latency"])} s por caso frente a {num(sol["latency"])} s{ratio}. '
                'Con imágenes y por el camino del Server (análisis en profundidad, 12-nov) mantiene la ventaja: ver «Con imágenes · MedReaMM». '
                'En raras (HPO v3, 13-nov) empata con Sol.')
    judge = sum(m['judgeCost'] for m in s['models'])
    failed = sum(m['judgeFailed'] for m in s['models'])
    pending = f' Sin terminar: {", ".join(s["pending"])}.' if s['pending'] else ''
    by_id = {m['id']: m for m in models}
    december = ''
    if all(k in by_id for k in ('astra63', 'sol62', 'fable52')):
        a, s62, fb = by_id['astra63'], by_id['sol62'], by_id['fable52']
        flat = lambda v: f'{v["wins"]} / {v["losses"]}, {p_text(v["p"])}'
        december = (
            f'<br><strong>17-dic · gpt-6.3-astra y gpt-6.2-sol</strong> (despliegues GlobalStandard de <code>dxgptbot</code>). '
            f'<strong>Astra no alcanza a Fable sin imágenes:</strong> {pct(a["groups"]["realcases"]["r1"])} frente a '
            f'{pct(fb["groups"]["realcases"]["r1"])} en casos reales ({a["vsFable"]["wins"]} / {a["vsFable"]["losses"]}, '
            f'{p_text(a["vsFable"]["p"])}); acierta lo mismo que gpt-6.1-sol ({flat(a["vsSol"])}), tarda {num(a["latency"])} s por caso '
            f'y cuesta {cents(a["genCost"])}, frente a {num(fb["latency"])} s y {cents(fb["genCost"])} de Fable. Con imágenes sí '
            'empata con Fable (ver «Con imágenes · MedReaMM»). '
            f'<strong>gpt-6.2-sol no mejora a gpt-6.1-sol:</strong> {pct(s62["groups"]["realcases"]["r1"])} frente a '
            f'{pct(sol["groups"]["realcases"]["r1"])} ({flat(s62["vsSol"])}; entre dos ejecuciones de 6.1 la diferencia fue 10 / 8), '
            f'pero tarda {num(s62["latency"])} s frente a {num(sol["latency"])} s y cuesta {cents(s62["genCost"])} frente a '
            f'{cents(sol["genCost"])}: escribe menos tokens de salida. En raras HPO v3 pierde con claridad '
            '(ver «gpt-6.2-sol frente a gpt-6.1-sol»).')
    if all(k in by_id for k in ('opus56', 'opus55', 'fable52')):
        o, o55, fb = by_id['opus56'], by_id['opus55'], by_id['fable52']
        flat = lambda v: f'{v["wins"]} / {v["losses"]}, {p_text(v["p"])}'
        december += (
            f'<br><strong>22-dic · Claude Opus 5.6</strong> (API de Anthropic), candidato a sustituir a Fable en el análisis en '
            f'profundidad. <strong>Queda por debajo de Fable con el criterio estricto y casi igual con el laxo.</strong> Estricto, en casos reales: P1 el '
            f'{pct(o["groups"]["realcases"]["r1"])} frente al {pct(fb["groups"]["realcases"]["r1"])} ({flat(o["vsFable"])}) y en R@5 el '
            f'{pct(o["groups"]["realcases"]["r5"])} frente al {pct(fb["groups"]["realcases"]["r5"])} ({flat(o["vsFable5"])}). Mejora a '
            f'Opus 5.5 ({pct(o55["groups"]["realcases"]["r1"])}) y a gpt-6.1-sol ({flat(o["vsSol"])}) en P1, no en R@5. Tarda '
            f'{num(o["latency"])} s por caso y cuesta {cents(o["genCost"])}, frente a {num(fb["latency"])} s y {cents(fb["genCost"])} de '
            'Fable: vale la mitad por token, pero escribe un tercio más. Su corte de entrenamiento es octubre de 2026, posterior a parte '
            'de los casos <code>live</code> (julio–octubre), así que su cifra podría estar algo inflada; en <code>urg</code>, que nunca '
            f'han sido públicos, acierta en P1 el {pct(o["groups"]["urg"]["r1"])} frente al {pct(fb["groups"]["urg"]["r1"])} de Fable. '
            '<br><strong>Lectura caso a caso (23-dic).</strong> La diferencia en R@5 es sobre todo de redacción: en 14 de los 15 casos que '
            'solo acierta Fable, Opus 5.6 nombra la enfermedad, pero como «A o B» o con otro nombre, y <code>graded_v3</code> no da por buena '
            'una disyunción (lleva «or» el 30 % de sus opciones, frente al 20 % de Fable y el 3 % de Sol). Si valen también los diagnósticos '
            'emparentados, Fable y Opus 5.6 quedan en 87,1 % y 84,8 % en P1 (10 / 5, p = 0,30), 95,7 % y 96,2 % en R@3, y 98,1 % y 98,6 % en R@5. '
            '<strong>Conclusión: Opus 5.6 puede sustituir a Fable</strong>; con imágenes también empatan (23-dic, más arriba). La primera '
            'conclusión, «Fable se queda», se apoyaba solo en el R@5 estricto. Raras HPO no se ha medido con Opus 5.6.')
    return f'''
  <div class="section">
    <div class="section-title"><code>narrative_v2</code> v0.2 · {len(s["models"])} modelos más (11-nov, 17-dic y 22-dic)</div>
    <div class="callout callout-info">
      Se añaden {len(s["models"])} modelos (los del 11-nov, para la página /aboutus; los de diciembre, como candidatos a sustituir a
      Fable y a Sol) con la misma configuración que la línea base: los mismos
      {b["total"]} casos, el prompt «5», la traducción de <code>urg</code> al inglés y el juez Gemini 3.8 Flash con
      <code>graded_v3</code> y la caché de notas compartida. Claude y grok van por las API de Anthropic y xAI; el resto, por Azure
      OpenAI y la API de Gemini. La comparación es con gpt-6.1-sol low, el modelo de diagnóstico, en los {b["n"]} casos reales.
      <br>{lead}
      <br>No se separan de Sol: {", ".join(ties)}. Quedan por debajo (p &lt; 0,05): {", ".join(behind)}.{pending}{december}
    </div>
    <div class="table-scroll">
    <table class="num">
      <thead><tr><th>Modelo</th><th>R@1 reales</th><th>R@1 raras</th><th>R@1 no raras</th><th>R@1 <code>live</code></th>
        <th>R@1 <code>urg</code></th><th>R@5 reales</th><th>R@1 <code>exam</code></th><th>R@1 total ({b["total"]})</th>
        <th>s/caso</th><th>Generación por caso</th><th>Frente a Sol (R@1 reales)</th><th>Ejecución</th></tr></thead>
      <tbody>
{rows}
      </tbody>
    </table>
    </div>
    <p class="note">McNemar exacto frente a gpt-6.1-sol low en los {b["n"]} casos reales. Más razonamiento en Sol o en Terra sube 1–2
      puntos, sin significación. gemini-3.8-flash es el mismo modelo que el juez: su cifra lleva esa salvedad. gpt-4o da diagnósticos
      menos específicos («Stress Fracture», «Lung Cancer») y el juez estricto solo acepta la misma enfermedad; sus listas están completas.
      Más oscuro = más acierto, en la misma escala para todos los porcentajes de la tabla. Generación a precio de lista (Anthropic,
      OpenAI, Google y xAI, consultados el 11-nov-2026) con los tokens de cada ejecución; en Gemini y grok, «≈» = tokens medios de una
      muestra de 20 casos (<code>token_sample_2026-11-11.json</code>), con el razonamiento facturado como salida. gemini-3.5-flash no
      tiene precio publicado. Gemini 4 duplica precio desde el 1-dic-2026. Juez de los {len(s["models"])} modelos nuevos: ≈ {num(judge, 2)} $,
      {failed} llamadas fallidas. Configuraciones: <code>config_&lt;modelo&gt;_n5_narrative_v2_v0_2.yaml</code>.</p>
  </div>
'''


def hpo_v3_section(data):
    s = data.get('hpoV3')
    if not s:
        return ''
    t = s['total']

    def cells(r):
        return (f'<td>{pct(r["terra"]["r1"])}</td><td>{pct(r["sol"]["r1"])}</td><td>{r["r1"]["wins"]} / {r["r1"]["losses"]}</td>'
                f'<td>{p_value(r["r1"]["p"])}</td><td>{pct(r["terra"]["r5"])}</td><td>{pct(r["sol"]["r5"])}</td>'
                f'<td>{r["r5"]["wins"]} / {r["r5"]["losses"]}</td><td>{p_value(r["r5"]["p"])}</td>')

    rows = '\n'.join(f'<tr><td>{r["label"]}</td><td>{thousands(r["n"])}</td>{cells(r)}</tr>' for r in s['rows'])
    rows += f'\n<tr class="group-row"><td>Total</td><td>{thousands(t["n"])}</td>{cells(t)}</tr>'
    worse = [r['label'] for r in s['rows'] if r['sol']['r1'] < r['terra']['r1']]
    return f'''
  <div class="section">
    <div class="section-title">Raras HPO v3 · gpt-6.1-sol frente a Terra 5.6 (10-nov)</div>
    <div class="callout callout-info">
      HPO v3 (<code>data29/data-repos/hpo-v2/README.md</code>) rehace los nombres sin gen con los criterios de David (tareas 3 y 4),
      saca 107 casos por la regla de la causa C y recupera 8 de RAMEDIS: {thousands(t["n"])} casos. Son las mismas listas de Terra
      (julio) y Sol (29-oct), puntuadas con Gemini 3.8 Flash y <code>graded_v3</code>, con el gold con gen o sin gen.
      <strong>Sol acierta en P1 el {pct(t["sol"]["r1"])} y Terra el {pct(t["terra"]["r1"])}</strong>
      ({t["r1"]["wins"]} / {t["r1"]["losses"]}, {p_text(t["r1"]["p"])}); en R@5, {pct(t["sol"]["r5"])} frente a {pct(t["terra"]["r5"])}
      ({t["r5"]["wins"]} / {t["r5"]["losses"]}, {p_text(t["r5"]["p"])}).
      {f'Sol queda por debajo solo en {", ".join(worse)}, dentro del azar.' if worse else 'Sol queda por delante en todos los datasets.'}
    </div>
    <div class="table-scroll">
    <table class="num">
      <thead><tr><th>Dataset</th><th>Casos</th><th>R@1 Terra</th><th>R@1 Sol</th><th>Gana / pierde</th><th>p</th>
        <th>R@5 Terra</th><th>R@5 Sol</th><th>Gana / pierde</th><th>p</th></tr></thead>
      <tbody>
{rows}
      </tbody>
    </table>
    </div>
    <p class="note">McNemar exacto; «gana» son los casos que acierta Sol y no Terra. Juez: ≈ {num(s["judgeCost"], 2)} $ las dos
      puntuaciones. El antes y después de la v3 con la misma rúbrica está en el README de Pipeline V5 (sección «HPO v3»). Las secciones
      de raras de más abajo son de HPO v2.</p>
  </div>
'''


def hpo_v3_fable_section(data):
    s = data.get('hpoV3Fable')
    if not s:
        return ''
    t = s['total']
    models = (('terra', 'Terra'), ('sol', 'Sol'), ('fable', 'Fable'))

    def cells(r):
        return ''.join(
            ''.join(f'<td>{pct(r[m][k])}</td>' for m, _ in models) +
            f'<td>{r[k]["wins"]} / {r[k]["losses"]}</td><td>{p_value(r[k]["p"])}</td>'
            for k in ('r1', 'r5'))

    rows = '\n'.join(f'<tr><td>{r["label"]}</td><td>{thousands(r["n"])}</td>{cells(r)}</tr>' for r in s['rows'])
    rows += f'\n<tr class="group-row"><td>Total</td><td>{thousands(t["n"])}</td>{cells(t)}</tr>'
    heads = ''.join(f'<th>R@{k} {name}</th>' for k in (1,) for _, name in models) + '<th>Fable / Sol</th><th>p</th>'
    heads += ''.join(f'<th>R@5 {name}</th>' for _, name in models) + '<th>Fable / Sol</th><th>p</th>'
    wins = [f'{r["label"]} (R@{k[1]}, {r[k]["wins"]} / {r[k]["losses"]}, {p_text(r[k]["p"])})'
            for r in s['rows'] for k in ('r1', 'r5') if r[k]['p'] < 0.05 and r[k]['wins'] > r[k]['losses']]
    losses = [f'{r["label"]} (R@{k[1]}, {r[k]["wins"]} / {r[k]["losses"]}, {p_text(r[k]["p"])})'
              for r in s['rows'] for k in ('r1', 'r5') if r[k]['p'] < 0.05 and r[k]['wins'] < r[k]['losses']]
    by_dataset = ''
    if wins or losses:
        by_dataset = ('Por dataset se compensa: ' + (f'gana en {", ".join(wins)}' if wins else '') +
                      ('; ' if wins and losses else '') + (f'pierde en {", ".join(losses)}' if losses else '') + '.')
    return f'''
  <div class="section">
    <div class="section-title">Raras HPO v3 · Claude Fable 5.2 frente a Sol y Terra (13-nov)</div>
    <div class="callout callout-info">
      Fable 5.2 es el modelo del análisis en profundidad de la web. Aquí se comprueba en raras con solo fenotipo, donde Opus 5 quedaba
      claramente por detrás de Sol (sección «Raras HPO v2 · Claude Opus 5»). Run completo de Fable low sobre los cuatro datasets pequeños
      de HPO v3 ({thousands(t["n"])} casos), con el mismo prompt (<code>juanjo_classic_v2</code>) y los mismos parámetros que las listas
      de Sol y Terra, y el mismo juez que su puntuación v3 (Gemini 3.8 Flash con <code>graded_v3</code>).
      <strong>Fable acierta en P1 el {pct(t["fable"]["r1"])} y Sol el {pct(t["sol"]["r1"])}</strong>
      ({t["r1"]["wins"]} / {t["r1"]["losses"]}, {p_text(t["r1"]["p"])}); en R@5, {pct(t["fable"]["r5"])} frente a {pct(t["sol"]["r5"])}
      ({t["r5"]["wins"]} / {t["r5"]["losses"]}, {p_text(t["r5"]["p"])}): empatan. A Terra le gana con claridad:
      {t["terraR1"]["wins"]} / {t["terraR1"]["losses"]} en R@1 y {t["terraR5"]["wins"]} / {t["terraR5"]["losses"]} en R@5.
      {by_dataset}
      En MyGene2, la mayoría de los casos que pierde son unas pocas enfermedades repetidas en varias familias (CLIFAHDD, artrogriposis
      distal tipo 5, opsismodisplasia, Gordon, Nager), así que la p exagera la diferencia.
      En raras con solo fenotipo Fable no marca la diferencia, pero tampoco empeora; su ventaja está en los casos reales narrados y
      con imágenes (secciones de arriba).
    </div>
    <div class="table-scroll">
    <table class="num">
      <thead><tr><th>Dataset</th><th>Casos</th>{heads}</tr></thead>
      <tbody>
{rows}
      </tbody>
    </table>
    </div>
    <p class="note">McNemar exacto sobre los casos que tienen los tres modelos; «Fable / Sol» son los casos que acierta Fable y no Sol, y
      al revés. Fable da {num(s["options"], 0)} opciones de mediana. Generación: {num(s["cost"], 2)} $, unos {num(100 * s["perCase"], 1)} c$
      por caso (líneas «Claude usage» del <code>emulator.log</code>, a {num(FABLE_PRICE[0], 0)} / {num(FABLE_PRICE[1], 0)} $ por millón de
      tokens), frente a ≈ 1 c$ de Sol. Juez: ≈ {num(s["judgeCost"], 2)} $. Configuraciones:
      <code>config_claudefable52_low_&lt;dataset&gt;_hpo_v3.yaml</code>.</p>
  </div>
'''


def sol62_section(data):
    """gpt-6.2-sol as a replacement for gpt-6.1-sol: narrative_v2, rare HPO v3 and what it would save in production."""
    h, ex = data.get('sol62'), data.get('extra')
    if not h or not ex:
        return ''
    s62 = next((m for m in ex['models'] if m['id'] == 'sol62'), None)
    base = data.get('baseline') or {}
    sol = next((m for m in base.get('models', []) if m['id'] == 'sol61'), None)
    if not s62 or not sol:
        return ''
    sol_cost = ex['baselineCost']['sol61'][0]
    t = h['total']
    saving = 1 - s62['genCost'] / sol_cost
    prod = PROD_SOL_30D
    rows = '\n'.join(
        f'<tr{" class=\"group-row\"" if r is t else ""}><td>{r["label"]}</td><td>{thousands(r["n"])}</td>'
        f'<td>{pct(r["sol62"]["r1"])}</td><td>{pct(r["sol"]["r1"])}</td><td>{r["r1"]["wins"]} / {r["r1"]["losses"]}</td><td>{p_value(r["r1"]["p"])}</td>'
        f'<td>{pct(r["sol62"]["r5"])}</td><td>{pct(r["sol"]["r5"])}</td><td>{r["r5"]["wins"]} / {r["r5"]["losses"]}</td><td>{p_value(r["r5"]["p"])}</td></tr>'
        for r in h['rows'] + [t])
    return f"""
  <div class="section">
    <div class="section-title">gpt-6.2-sol frente a gpt-6.1-sol · candidato a modelo de diagnóstico (17-dic)</div>
    <div class="callout callout-info">
      gpt-6.2-sol (GA 17-nov, mismo precio por token que 6.1) con el despliegue GlobalStandard de <code>dxgptbot</code>, el mismo
      prompt, esfuerzo <code>low</code> y el mismo juez que las listas de 6.1. <strong>No sustituye a 6.1: pierde en raras.</strong>
      En los cuatro datasets de HPO v3 que corrió Fable ({thousands(t["n"])} casos) acierta en P1 el {pct(t["sol62"]["r1"])} frente al
      {pct(t["sol"]["r1"])} de 6.1 ({t["r1"]["wins"]} / {t["r1"]["losses"]}, {p_text(t["r1"]["p"])}) y en R@5 el {pct(t["sol62"]["r5"])}
      frente al {pct(t["sol"]["r5"])} ({t["r5"]["wins"]} / {t["r5"]["losses"]}, {p_text(t["r5"]["p"])}). Da listas algo más cortas
      (4,5 diagnósticos de media frente a 5,0), lo que explica parte de la caída en R@5, pero no la de P1.
      En <code>narrative_v2</code> empata: {pct(s62["groups"]["realcases"]["r1"])} frente a {pct(sol["groups"]["realcases"]["r1"])} en casos
      reales ({s62["vsSol"]["wins"]} / {s62["vsSol"]["losses"]}, {p_text(s62["vsSol"]["p"])}).
      <br>A cambio es más rápido y más barato: {num(s62["latency"])} s por caso frente a {num(sol["latency"])} s en <code>narrative_v2</code>, y
      {cents(s62["genCost"])} frente a {cents(sol_cost)} ({num(100 * saving, 0)} % menos), porque escribe menos tokens de salida.
      En producción, gpt-6.1-sol hizo {thousands(prod["calls"])} diagnósticos en los 30 días hasta el 17-dic, por
      {num(prod["cost"], 0)} $ ({num(prod["seconds"])} s de media por llamada; <code>costtracking</code>, precios del código).
      Con ese ahorro serían unos {num(prod["cost"] * saving, 0)} $ al mes: no compensan unos 7 puntos menos en P1 en raras.
      Configuraciones: <code>config_gpt62sol_low_n5_narrative_v2_v0_2.yaml</code> y <code>config_gpt62sol_low_&lt;dataset&gt;_hpo_v3.yaml</code>.
    </div>
    <div class="table-scroll">
    <table class="num">
      <thead><tr><th>Dataset</th><th>Casos</th><th>R@1 6.2</th><th>R@1 6.1</th><th>6.2 / 6.1</th><th>p</th>
        <th>R@5 6.2</th><th>R@5 6.1</th><th>6.2 / 6.1</th><th>p</th></tr></thead>
      <tbody>
{rows}
      </tbody>
    </table>
    </div>
  </div>
"""


def build_html(data):
    # Judge and prompt behind the main narrative figures: the report reads each model's latest run,
    # so re-running one model with another judge would mix them
    setups = sorted({(m['judge'], m['judgePrompt']) for m in data['models']})
    judge_names = {'gemini-2.5-pro': 'Gemini 2.5 Pro', 'gemini-3.8-flash': 'Gemini 3.8 Flash', 'claude-opus-5-5': 'Claude Opus 5.5'}
    judge_name = ' y '.join(dict.fromkeys(judge_names.get(j, j) for j, _ in setups))
    judge_prompt = ' + '.join(dict.fromkeys(v for _, v in setups))
    mixed_note = ''
    if len(setups) > 1:
        mixed_note = ('  <p><strong>Aviso: las cifras principales mezclan jueces.</strong> ' +
                      ', '.join(f"{m['name']}: {judge_names.get(m['judge'], m['judge'])} con {m['judgePrompt']}" for m in data['models']) +
                      '. Hay que volver a puntuar todos los modelos con el mismo juez.</p>')
        print('WARNING: the main narrative runs mix judges or judge prompts:',
              ', '.join(f"{m['id']} {m['judge']} {m['judgePrompt']}" for m in data['models']))
    models = {m['id']: m for m in data['models']}
    best = data['models'][0]
    base = models[BASELINE]
    ddd = data['hpo'][0]
    hpo_total = data['hpoTotal']
    unseen_min = min(data['cutoffs'], key=lambda c: c['unseenPublic'])
    sol_total = (data.get('hpoSol') or {}).get('total')
    sol_rare = (f'. gpt-6.1-sol: {pct(sol_total["sol"]["r1"])} sobre {thousands(sol_total["n"])} casos, {p_text(sol_total["r1"]["p"])}'
                if sol_total else '')
    summary_r1 = data['mcnemar']['realcases_r1']['rows']

    def stratum_card(key, label):
        top = max(data['models'], key=lambda m: m['groups'][key]['r1'])
        n = top['groups'][key]['n']
        if top['id'] == BASELINE:
            sub = f'{top["name"]}, R@1 ({n} casos)'
        else:
            test = next(r for r in data['mcnemar'][f'{key}_r1']['rows'] if r['id'] == top['id'])
            sub = (f'{top["name"]}, R@1 ({n} casos). Terra 5.6: {pct(base["groups"][key]["r1"])}; '
                   f'{test["wins"]} / {test["losses"]} casos, {p_text(test["p"])}')
            pooled = (data.get('rerun') or {}).get('pooled')
            if pooled and top['id'] == 'sol61':
                sub += (f'. Con dos ejecuciones de cada uno: {pct(pooled[key]["a"])} frente a {pct(pooled[key]["b"])}, '
                        f'{p_text(pooled[key]["p"])}')
        return '\n'.join([f'      <div class="card"><div class="card-label">Mejor en {label.lower()}</div>',
                          f'        <div class="card-value">{pct(top["groups"][key]["r1"])}</div>',
                          f'        <div class="card-sub">{sub}</div></div>'])
    best_test = next(r for r in summary_r1 if r['id'] == best['id'])
    judge_cost = sum(m['judgeCost'] for m in data['models'])
    js_data = json.dumps(data, ensure_ascii=False, separators=(',', ':'))
    today = date.today()
    months = ['ene', 'feb', 'mar', 'abr', 'may', 'jun', 'jul', 'ago', 'sep', 'oct', 'nov', 'dic']
    stamp = f'{today.day} {months[today.month - 1]} {today.year}'

    return f'''<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>DxGPT — Pipeline V5</title>
<link rel="stylesheet" href="benchmark-report-strict.css">
<style>
  .dot {{ width: 10px; height: 10px; border-radius: 50%; display: inline-block; vertical-align: middle; }}
  .heat td {{ text-align: center; font-variant-numeric: tabular-nums; }}
  .heat td:first-child {{ text-align: left; white-space: nowrap; }}
  .heat th {{ text-align: center; }}
  .heat th:first-child {{ text-align: left; }}
  .num td {{ font-variant-numeric: tabular-nums; }}
  .stack-track {{ gap: 2px; background: #f1f5f9; }}
  .stack-row {{ grid-template-columns: 200px 1fr 120px; }}
  .stack-val {{ font-weight: 600; font-size: 0.78rem; }}
  .viz-toolbar .viz-tabs + .viz-tabs {{ margin-left: auto; }}
  .explain {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 16px; }}
  .explain .card p {{ font-size: 0.86rem; margin-top: 6px; }}
  .svg-chart text {{ font-variant-numeric: tabular-nums; }}
  .group-row td {{ background: #f8fafc; font-weight: 600; font-size: 0.82rem; }}
  @media (max-width: 640px) {{ .stack-row {{ grid-template-columns: 120px 1fr 92px; }} .section {{ padding: 20px 16px; }} }}
</style>
</head>
<body>
<div class="hero">
  <div class="hero-badge">Borrador · Pipeline V5 <code>{judge_prompt}</code> · {stamp}</div>
  <h1>Pipeline V5: narrativo y raras</h1>
  <p>{f"<code>narrative_v2</code> v0.2, con los casos reales validados por David: la línea base oficial y los 17 modelos añadidos el 11-nov están en las primeras secciones, con juez Gemini 3.8 Flash. Raras HPO v3 (2.907 casos) y MedReaMM con imágenes también tienen ya cifras con el evaluador V5 y Flash; con imágenes, también Claude Fable 5.2 por el análisis en profundidad del Server (12-nov), y Fable 5.2 en raras HPO v3 (13-nov). Debajo, la v0.1 (sin validación clínica), las pruebas hechas con ella y raras HPO v2 (3.006 casos), con juez {judge_name} salvo donde se indica." if data.get("baseline") else f"<code>narrative_v2</code> v0.1 (300 casos, sin validación clínica) y raras HPO v2 (3.006 casos), con el evaluador V5 y juez {judge_name}."}
     La serie histórica (Pipeline V4, <code>all_256_clean</code>) sigue en el informe strict de texto.</p>
{mixed_note}
  <p class="hero-nav">
    <a href="benchmark-report-v5.html">V5 (este)</a> ·
    <a href="benchmark-report-strict-texto.html">Texto V4 strict</a> ·
    <a href="benchmark-report-strict-multimodal.html">Multimodal</a> ·
    <a href="benchmark-report-jueces.html">Jueces</a> ·
    <a href="pipeline/pipeline-v5.md">Cómo funciona V5</a>
  </p>
</div>
<div class="container">
{baseline_section(data)}
{extra_section(data)}
  <div class="section">
    <div class="section-title">Resumen{" de la v0.1 (sin validación clínica)" if data.get("baseline") else ""}</div>
    <div class="cards">
{stratum_card('realRare', 'Raras, casos reales')}
{stratum_card('realCommon', 'No raras, casos reales')}
      <div class="card"><div class="card-label">Raras HPO v2, Terra 5.6</div>
        <div class="card-value">{pct(hpo_total['v5v2']['r1'])}</div>
        <div class="card-sub">R@1 aceptando también el nombre sin gen; {pct(hpo_total['v4']['r1'])} con V4 strict sobre las mismas listas{sol_rare}</div></div>
      <div class="card"><div class="card-label"><code>live</code> no visto</div>
        <div class="card-value">{unseen_min['unseenPublic']}–150</div>
        <div class="card-sub">casos publicados después del corte de cada modelo (el mínimo es {unseen_min['model']})</div></div>
    </div>
    <div class="callout callout-info">
      Cifra principal: <strong>R@1 estricta en casos reales (<code>live</code>+<code>urg</code>), por separado en raras y en no
      raras</strong>: son poblaciones distintas y mezclarlas diluye las diferencias. La cifra conjunta de casos reales
      ({pct(best['groups']['realcases']['r1'])} con {best['name']}, {pct(base['groups']['realcases']['r1'])} con Terra 5.6,
      {p_text(best_test['p'])}) queda como secundaria. <code>exam</code> apenas separa a los modelos y <code>synth</code> es demasiado fácil. La nota estricta solo cuenta la misma enfermedad (nota 2 del
      juez); la laxa (2 o 1) es de uso interno. {"Estas cifras son de la v0.1, sin validación clínica; las oficiales son las de la sección anterior." if data.get("baseline") else "Todo es provisional hasta que David valide <code>narrative_v2</code>: las listas no cambiarán, solo se re-puntúan."} Más abajo, otras pruebas: Terra repetido para medir cuánto varía una ejecución,
      esfuerzo de razonamiento <code>medium</code>, una capa agéntica offline sobre las listas de Terra y de Sol, y Sol frente a
      Terra en raras.
    </div>
  </div>

  <div class="section">
    <div class="section-title">Qué cambia respecto a V4</div>
    <div class="explain">
      <div class="card"><div class="card-label">El juez ve todos los casos</div>
        <p>En V4 el juez solo entraba si las capas automáticas (códigos ICD-10 y SapBERT) no encontraban nada. En V5 solo el
           código SNOMED idéntico decide sin juez; todo lo demás lo juzga Gemini 2.5 Pro.</p></div>
      <div class="card"><div class="card-label">Una nota por opción</div>
        <p>El juez puntúa cada diagnóstico de la lista: 2 = misma enfermedad, 1 = relacionada, 0 = otra. La posición del
           acierto es la del primer 2, no la de la primera capa que acertaba.</p></div>
      <div class="card"><div class="card-label">Gold tal como está escrito</div>
        <p>El juez lee el diagnóstico de referencia del dataset y sus nombres aceptados, no el texto normalizado por Azure,
           que a veces nombraba otra enfermedad.</p></div>
    </div>
    <p class="note">Detalle, reglas del juez y cómo ejecutarlo: <a href="pipeline/pipeline-v5.md">docs/pipeline/pipeline-v5.md</a>.</p>
  </div>

  <div class="section">
    <div class="section-title">narrative_v2 · 300 casos · seis modelos</div>
    <div class="callout callout-warn">
      Mismo prompt (<code>juanjo_classic_v2</code>) y esfuerzo <code>low</code> en todos. Gemini 3 Pro ya no existe en la API
      de Google: se usa gemini-3.1-pro-preview. Los bloques: <code>live</code> = 150 case reports de PubMed de jul–oct 2026;
      <code>urg</code> = 60 urgencias en español; <code>exam</code> = 60 viñetas MedQA/MedBullets; <code>synth</code> = 30 raras sintéticas.
    </div>

    <div class="viz-panel">
      <div class="viz-panel-title"><span>Casos reales frente a preguntas de examen</span>
        <div class="viz-tabs" id="dumbbell-tabs">
          <button type="button" class="viz-tab active" data-k="r1">R@1</button>
          <button type="button" class="viz-tab" data-k="r5">R@5</button>
        </div>
      </div>
      <div class="viz-panel-sub">En examen todos los modelos están en una franja estrecha; en casos reales se separan.
        La distancia entre los dos puntos es lo que pierde cada modelo al pasar de viñetas de examen a casos reales.</div>
      <div class="svg-wrap"><svg id="dumbbell-svg" class="svg-chart" viewBox="0 0 680 330" role="img" aria-label="R@1 en casos reales y en examen por modelo"></svg></div>
      <div class="viz-legend">
        <span class="viz-legend-item"><svg width="12" height="12"><circle cx="6" cy="6" r="5" fill="#475569"/></svg>Casos reales (<code>live</code>+<code>urg</code>, 210)</span>
        <span class="viz-legend-item"><svg width="12" height="12"><circle cx="6" cy="6" r="4.5" fill="#fff" stroke="#475569" stroke-width="2"/></svg>Preguntas de examen (<code>exam</code>, 60)</span>
      </div>
    </div>

    <div class="viz-panel" style="margin-top:20px">
      <div class="viz-panel-title"><span>Acierto por bloque</span>
        <div class="viz-tabs" id="heat-tabs">
          <button type="button" class="viz-tab active" data-k="r1">R@1</button>
          <button type="button" class="viz-tab" data-k="r5">R@5</button>
          <button type="button" class="viz-tab" data-k="laxR5">R@5 laxa</button>
        </div>
      </div>
      <div class="viz-panel-sub">Más oscuro = más acierto, en la misma escala para toda la tabla. «<code>live</code> sin ver» quita los casos publicados antes del corte de cada modelo.</div>
      <div class="table-scroll"><table class="heat" id="heat-table"></table></div>
    </div>

    <div style="margin-top:20px">
      <div class="viz-panel">
        <div class="viz-panel-title"><span>Diferencia con Terra 5.6, caso a caso</span></div>
        <div class="viz-toolbar">
          <div class="viz-tabs" id="mc-subset-tabs">
            <button type="button" class="viz-tab active" data-s="realRare">Raras reales</button>
            <button type="button" class="viz-tab" data-s="realCommon">No raras reales</button>
            <button type="button" class="viz-tab" data-s="realcases">Reales, conjunto</button>
            <button type="button" class="viz-tab" data-s="total">Total</button>
          </div>
          <div class="viz-tabs" id="mc-k-tabs">
            <button type="button" class="viz-tab active" data-k="1">R@1</button>
            <button type="button" class="viz-tab" data-k="5">R@5</button>
          </div>
        </div>
        <div class="viz-panel-sub">Casos que el modelo acierta y Terra 5.6 no (derecha) y al revés (izquierda). p de McNemar exacto:
          por debajo de 0,05 la diferencia difícilmente es casualidad.</div>
        <div class="svg-wrap"><svg id="mc-svg" class="svg-chart" viewBox="0 0 680 300" role="img" aria-label="Casos ganados y perdidos frente a Terra 5.6"></svg></div>
        <div class="viz-legend">
          <span class="viz-legend-item"><span class="viz-swatch" style="background:#2a78d6"></span>Acierta el modelo, falla Terra 5.6</span>
          <span class="viz-legend-item"><span class="viz-swatch" style="background:#e34948"></span>Acierta Terra 5.6, falla el modelo</span>
        </div>
      </div>
      <div class="viz-panel" style="margin-top:20px">
        <div class="viz-panel-title"><span>Acierto frente a latencia</span>
          <div class="viz-tabs" id="scatter-tabs">
            <button type="button" class="viz-tab active" data-k="r1">R@1</button>
            <button type="button" class="viz-tab" data-k="r5">R@5</button>
          </div>
        </div>
        <div class="viz-panel-sub">Casos reales. Latencia: mediana por caso con 8 llamadas en paralelo (4 en Opus), incluida la traducción de <code>urg</code>. Escala logarítmica.</div>
        <div class="svg-wrap"><svg id="scatter-svg" class="svg-chart" viewBox="0 0 680 320" role="img" aria-label="Acierto en casos reales frente a latencia"></svg></div>
      </div>
    </div>

    <div class="viz-panel" style="margin-top:20px">
      <div class="viz-panel-title"><span>En qué posición acierta cada modelo</span>
        <div class="viz-tabs" id="stack-tabs">
          <button type="button" class="viz-tab active" data-g="realcases">Casos reales</button>
          <button type="button" class="viz-tab" data-g="realRare">Raras reales</button>
          <button type="button" class="viz-tab" data-g="realCommon">No raras reales</button>
          <button type="button" class="viz-tab" data-g="total">Total</button>
          <button type="button" class="viz-tab" data-g="live">live</button>
          <button type="button" class="viz-tab" data-g="urg">urg</button>
          <button type="button" class="viz-tab" data-g="exam">exam</button>
        </div>
      </div>
      <div class="viz-panel-sub">Cada barra es el 100 % de los casos del bloque; el hueco gris del final son los casos sin acierto estricto.
        Claude Opus 5 da listas de unas 10 opciones, por eso es el único con aciertos en P6 o más.</div>
      <div class="viz-legend" style="margin:0 0 10px">
        <span class="viz-legend-item"><span class="viz-swatch" style="background:#1c5cab"></span>P1</span>
        <span class="viz-legend-item"><span class="viz-swatch" style="background:#3987e5"></span>P2–P3</span>
        <span class="viz-legend-item"><span class="viz-swatch" style="background:#86b6ef"></span>P4–P5</span>
        <span class="viz-legend-item"><span class="viz-swatch" style="background:#b7d3f6"></span>P6 o más</span>
        <span class="viz-legend-item"><span class="viz-swatch" style="background:#f1f5f9;border:1px solid #e2e8f0"></span>Sin acierto</span>
      </div>
      <div id="stack-container"></div>
    </div>

    <h3>Tabla completa (300 casos)</h3>
    <div class="table-scroll">
    <table class="num">
      <thead><tr><th>Modelo</th><th>R@1</th><th>R@3</th><th>R@5</th><th>Cobertura</th><th>Pos. media</th>
        <th>R@1 casos reales</th><th>R@5 laxa</th><th>Opciones (mediana)</th><th>s/caso</th><th>Coste juez</th></tr></thead>
      <tbody>
{models_table(data)}
      </tbody>
    </table>
    </div>
    <p class="note">Cobertura = acierto en cualquier posición; con listas de distinta longitud solo R@1 y R@5 son comparables.
      Juez: {sum(m['judgeCalls'] for m in data['models'])} llamadas, ≈ {num(judge_cost, 0)} $ los seis runs,
      {sum(m['judgeErrors'] for m in data['models'])} casos con error del juez. Runs:
      {', '.join(f"{m['model']} <code>{m['run']}</code>" for m in data['models'])}.</p>

    <h3>Diferencia con Terra 5.6 en casos reales (210 casos)</h3>
    <div class="table-scroll">
    <table class="num">
      <thead><tr><th>Modelo</th><th>R@1 gana / pierde</th><th>Neto</th><th>p</th><th>R@5 gana / pierde</th><th>Neto</th><th>p</th></tr></thead>
      <tbody>
{mcnemar_table(data)}
      </tbody>
    </table>
    </div>
  </div>

{v02_section(data)}
{rerun_section(data)}
  <div class="section">
    <div class="section-title">Contaminación · ¿pudo ver el modelo los casos <code>live</code>?</div>
    <div class="callout callout-info">
      El bloque <code>live</code> se eligió por fecha de entrada en PubMed (desde el 1-jul-2026), pero muchas revistas publican
      online antes. Abajo, cada caso por su <strong>primera fecha pública</strong> y las fechas de corte que declaran los
      proveedores. gemini-3.1-pro-preview (ene-2025) y gpt-5.4-mini (ago-2025) quedan fuera del gráfico, a la izquierda.
    </div>
    <div class="viz-panel">
      <div class="viz-panel-title"><span>Casos <code>live</code> por mes y cortes de los modelos</span></div>
      <div class="viz-panel-sub">Barras: casos por mes de primera publicación (online, PubMed o PMC). Líneas verticales: fin del mes de corte de cada modelo.
        Lo que queda a la izquierda de la línea de un modelo pudo estar en su entrenamiento.</div>
      <div class="svg-wrap"><svg id="timeline-svg" class="svg-chart" viewBox="0 0 680 300" role="img" aria-label="Casos live por mes de publicación y cortes de los modelos"></svg></div>
    </div>
    <h3>Fechas de corte</h3>
    <div class="table-scroll">
    <table>
      <thead><tr><th>Modelo</th><th>Corte</th><th>Lanzado</th><th><code>live</code> sin ver (entrada en PubMed)</th><th><code>live</code> sin ver (primera publicación)</th><th>Fuente</th></tr></thead>
      <tbody>
{cutoffs_table(data)}
      </tbody>
    </table>
    </div>
    <p class="note">Ningún modelo declara un corte posterior a junio de 2026. Sin los casos que pudo ver, el R@1 de cada modelo en
      <code>live</code> cambia 1–2 puntos y no a su favor: gpt-6.1-terra acierta {pct(models['terra61']['groups']['liveUnseen']['r1'])}
      en los {models['terra61']['groups']['liveUnseen']['n']} casos que no pudo ver y {pct(models['terra61']['groups']['live']['r1'])} en todo
      <code>live</code>. Una fecha de corte es lo que declara el proveedor; no descarta preprints.</p>
  </div>

{effort_section(data)}
{n5_section(data)}
{medreamm_section(data)}
{poc_section(data)}
{judges_section(data)}
{graded_v3_section(data)}
{hpo_v3_section(data)}
{hpo_v3_fable_section(data)}{sol62_section(data)}
  <div class="section">
    <div class="section-title">Raras HPO v2 · Terra 5.6 low · 3.006 casos</div>
    <div class="callout callout-info">
      Mismas listas de Terra que el benchmark HPO strict de septiembre; solo cambian el evaluador y lo que se acepta como correcto.
      En raras el modelo solo ve una lista de síntomas, nunca un estudio genético, pero muchos gold llevan el gen en el nombre.
      <ul style="margin:8px 0 0 20px">
        <li><strong>V4 strict</strong>: el informe de septiembre.</li>
        <li><strong>V5, gold con gen (original)</strong>: solo vale el diagnóstico tal como venía en el dataset, con su gen.</li>
        <li><strong>V5, gold con gen o sin gen (v2)</strong>: el mismo run, pero vale también el nombre de la enfermedad sin gen.</li>
      </ul>
      Las tres columnas, sobre los 3.006 casos que quedan tras quitar los 11 de gold dudoso de T3. Solo se aplica a raras:
      en <code>narrative_v2</code> el gold ya está al nivel de enfermedad.
    </div>
{gene_explainer(data)}
    <div class="viz-panel">
      <div class="viz-panel-title"><span>Acierto por dataset con cada evaluación</span>
        <div class="viz-tabs" id="hpo-tabs">
          <button type="button" class="viz-tab active" data-k="r1">R@1</button>
          <button type="button" class="viz-tab" data-k="r5">R@5</button>
        </div>
      </div>
      <div class="viz-panel-sub">DDD y LIRICAL son los datasets con gen o subtipo genético en el gold: ahí es donde aceptar el nombre sin gen cambia la nota.</div>
      <div class="svg-wrap"><svg id="hpo-svg" class="svg-chart" viewBox="0 0 680 320" role="img" aria-label="Acierto HPO por dataset con V4 strict, V5 con gold con gen y V5 con gold con gen o sin gen"></svg></div>
      <div class="viz-legend">
        <span class="viz-legend-item"><span class="viz-swatch" style="background:#94a3b8"></span>V4 strict (sept)</span>
        <span class="viz-legend-item"><span class="viz-swatch" style="background:#86b6ef"></span>V5, gold con gen (original)</span>
        <span class="viz-legend-item"><span class="viz-swatch" style="background:#1c5cab"></span>V5, gold con gen o sin gen (v2)</span>
      </div>
    </div>
    <div class="table-scroll">
    <table class="num">
      <thead><tr><th>Dataset</th><th>Casos</th><th>Con nombre sin gen</th><th>R@1 V4</th><th>R@1 V5 con gen</th><th>R@1 V5 con o sin gen</th>
        <th>R@5 V4</th><th>R@5 V5 con gen</th><th>R@5 V5 con o sin gen</th></tr></thead>
      <tbody>
{hpo_table(data)}
      </tbody>
    </table>
    </div>
    <div class="callout callout-warn">
      <strong>DDD se lee en dos partes.</strong> En los {thousands(ddd['split']['withClinical']['n'])} casos con nombre sin gen, R@1 pasa de
      {pct(ddd['split']['withClinical']['orig']['r1'])} a {pct(ddd['split']['withClinical']['v2']['r1'])}. A los
      {ddd['split']['withoutClinical']['n']} restantes no se les añadió nombre sin gen, porque quedaría un rasgo genérico (de «SETD5-related
      intellectual disability» quedaría «intellectual disability») o el nombre ya está en la lista HPO. Se quedan en
      {pct(ddd['split']['withoutClinical']['v2']['r1'])}: sin estudio genético no tienen un diagnóstico propio.
      Los nombres sin gen los propuso Gemini 2.5 Pro y están pendientes de revisión clínica.
      Juez: {thousands(hpo_total['judgeCalls'])} llamadas, ≈ {num(hpo_total['judgeCost'], 0)} $.
    </div>
  </div>

{hpo_sol_section(data)}
{hpo_opus_section(data)}
{hpo_syn_section(data)}
{hpo_sermas_section(data)}
  <div class="section">
    <div class="section-title">Serie histórica · all_256_clean</div>
    <div class="table-scroll">
    <table class="num">
      <thead><tr><th>Modelo</th><th>Evaluación</th><th>R@1</th><th>R@3</th><th>R@5</th></tr></thead>
      <tbody>
{all256_table()}
      </tbody>
    </table>
    </div>
    <p class="note"><code>all_256_clean</code> queda como serie histórica con V4 strict: el 63 % son preguntas de examen y 24 gold no son una enfermedad.
      El resto de modelos está en <a href="benchmark-report-strict-texto.html">el informe strict de texto</a>.</p>
  </div>
</div>
<footer>Borrador interno · Pipeline V5 · generado con <code>bench/pipelines/pipeline_v5/main/build_report.py</code> el {today.isoformat()}</footer>
<div id="viz-tooltip" class="viz-tooltip"></div>
<script>
var DATA = {js_data};
{CHART_JS}
</script>
</body>
</html>
'''


CHART_JS = r'''
(function () {
  var MODELS = DATA.models;
  var byId = {};
  MODELS.forEach(function (m) { byId[m.id] = m; });
  var INK = '#1e293b', MUTED = '#64748b', GRID = '#e2e8f0', AXIS = '#cbd5e1';

  function f1(v) { return v == null ? '—' : v.toFixed(1).replace('.', ','); }
  function pc(v) { return v == null ? '—' : f1(v) + ' %'; }
  function esc(s) { return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;'); }

  var tooltip = document.getElementById('viz-tooltip');
  function showTip(evt, html) {
    tooltip.innerHTML = html;
    tooltip.style.opacity = '1';
    var x = evt.clientX + 14, y = evt.clientY + 14;
    if (x + 290 > window.innerWidth) x = evt.clientX - 295;
    if (y + 150 > window.innerHeight) y = evt.clientY - 150;
    tooltip.style.left = x + 'px';
    tooltip.style.top = y + 'px';
  }
  function hideTip() { tooltip.style.opacity = '0'; }
  function bindTips(svg, selector, html) {
    Array.prototype.forEach.call(svg.querySelectorAll(selector), function (el) {
      el.addEventListener('mousemove', function (e) { showTip(e, html(el)); });
      el.addEventListener('mouseleave', hideTip);
    });
  }
  function tabs(id, onSelect) {
    var root = document.getElementById(id);
    root.addEventListener('click', function (e) {
      var btn = e.target.closest('.viz-tab');
      if (!btn) return;
      Array.prototype.forEach.call(root.querySelectorAll('.viz-tab'), function (b) { b.classList.remove('active'); });
      btn.classList.add('active');
      onSelect(btn);
    });
  }
  function text(x, y, s, opts) {
    opts = opts || {};
    return '<text x="' + x.toFixed(1) + '" y="' + y.toFixed(1) + '" text-anchor="' + (opts.anchor || 'start') +
      '" fill="' + (opts.fill || INK) + '" font-size="' + (opts.size || 11) + '"' +
      (opts.weight ? ' font-weight="' + opts.weight + '"' : '') + '>' + s + '</text>';
  }

  // 1) Dumbbell: real cases vs exam
  var dumbK = 'r1';
  function renderDumbbell() {
    var svg = document.getElementById('dumbbell-svg');
    var W = 680, padL = 190, padR = 40, padT = 30, row = 44, H = padT + row * MODELS.length + 36;
    svg.setAttribute('viewBox', '0 0 ' + W + ' ' + H);
    var x0 = 30, x1 = 100;
    function sx(v) { return padL + (v - x0) / (x1 - x0) * (W - padL - padR); }
    var rows = MODELS.slice().sort(function (a, b) { return b.groups.realcases[dumbK] - a.groups.realcases[dumbK]; });
    var out = [];
    for (var t = 30; t <= 100; t += 10) {
      out.push('<line x1="' + sx(t) + '" y1="' + (padT - 8) + '" x2="' + sx(t) + '" y2="' + (H - 30) + '" stroke="' + GRID + '"/>');
      out.push(text(sx(t), H - 12, t + ' %', { anchor: 'middle', fill: MUTED, size: 10.5 }));
    }
    rows.forEach(function (m, i) {
      var y = padT + i * row + row / 2;
      var real = m.groups.realcases[dumbK], exam = m.groups.exam[dumbK];
      out.push(text(padL - 14, y + 4, esc(m.name), { anchor: 'end', weight: m.id === 'terra56' ? 700 : 600 }));
      out.push('<line x1="' + sx(real) + '" y1="' + y + '" x2="' + sx(exam) + '" y2="' + y + '" stroke="' + m.color + '" stroke-width="2" opacity="0.6"/>');
      out.push('<circle cx="' + sx(exam) + '" cy="' + y + '" r="6" fill="#fff" stroke="' + m.color + '" stroke-width="2.5"/>');
      out.push('<circle cx="' + sx(real) + '" cy="' + y + '" r="6.5" fill="' + m.color + '" stroke="#fff" stroke-width="2"/>');
      out.push(text(sx(real) - 11, y + 4, pc(real), { anchor: 'end', size: 10.5, weight: 700 }));
      out.push(text(sx(exam) + 11, y + 4, pc(exam), { anchor: 'start', size: 10.5, fill: MUTED }));
      out.push('<rect class="hit" data-id="' + m.id + '" x="0" y="' + (y - row / 2) + '" width="' + W + '" height="' + row + '" fill="transparent"/>');
    });
    svg.innerHTML = out.join('');
    bindTips(svg, '.hit', function (el) {
      var m = byId[el.getAttribute('data-id')], k = dumbK === 'r1' ? 'R@1' : 'R@5';
      return '<strong>' + esc(m.name) + '</strong><br>' + k + ' casos reales: <b>' + pc(m.groups.realcases[dumbK]) + '</b> (n=210)<br>' +
        k + ' examen: <b>' + pc(m.groups.exam[dumbK]) + '</b> (n=60)<br>Diferencia: ' + f1(m.groups.exam[dumbK] - m.groups.realcases[dumbK]) + ' puntos';
    });
  }
  tabs('dumbbell-tabs', function (b) { dumbK = b.getAttribute('data-k'); renderDumbbell(); });

  // 2) Heat table by block
  var heatK = 'r1';
  var HEAT_COLS = [['realRare', 'Raras reales'], ['realCommon', 'No raras reales'], ['realcases', 'live+urg'], ['total', 'Total'],
                   ['live', 'live'], ['urg', 'urg'], ['exam', 'exam'],
                   ['synth', 'synth'], ['rare', 'Raras'], ['common', 'No raras'], ['liveUnseen', 'live sin ver']];
  var RAMP = ['#cde2fb', '#b7d3f6', '#9ec5f4', '#86b6ef', '#6da7ec', '#5598e7', '#3987e5', '#2a78d6', '#256abf', '#1c5cab', '#184f95'];
  function renderHeat() {
    var vals = [];
    MODELS.forEach(function (m) { HEAT_COLS.forEach(function (c) { vals.push(m.groups[c[0]][heatK]); }); });
    var lo = Math.min.apply(null, vals), hi = Math.max.apply(null, vals);
    var head = '<thead><tr><th>Modelo</th>' + HEAT_COLS.map(function (c) {
      return '<th>' + c[1] + '<br><span style="font-weight:400;text-transform:none">n=' + MODELS[0].groups[c[0]].n + (c[0] === 'liveUnseen' ? '*' : '') + '</span></th>';
    }).join('') + '</tr></thead>';
    var body = MODELS.map(function (m) {
      return '<tr><td><span class="dot" style="background:' + m.color + '"></span> ' + esc(m.name) + '</td>' + HEAT_COLS.map(function (c) {
        var g = m.groups[c[0]], v = g[heatK];
        var idx = Math.round((v - lo) / Math.max(1, hi - lo) * (RAMP.length - 1));
        var fg = idx >= 6 ? '#ffffff' : INK;
        var title = c[0] === 'liveUnseen' ? ' title="' + g.n + ' casos sin ver"' : '';
        return '<td style="background:' + RAMP[idx] + ';color:' + fg + '"' + title + '>' + f1(v) + '</td>';
      }).join('') + '</tr>';
    }).join('');
    document.getElementById('heat-table').innerHTML = head + '<tbody>' + body + '</tbody>' +
      '<caption style="caption-side:bottom;text-align:left;font-size:0.76rem;color:' + MUTED + ';padding-top:8px">Porcentajes. ' +
      '* «live sin ver» tiene n distinto por modelo: ' + MODELS.map(function (m) { return esc(m.model) + ' ' + m.groups.liveUnseen.n; }).join(', ') + '.</caption>';
  }
  tabs('heat-tabs', function (b) { heatK = b.getAttribute('data-k'); renderHeat(); });

  // 3) Wins / losses vs Terra 5.6
  var mcSubset = 'realRare', mcK = '1';
  function renderMc() {
    var svg = document.getElementById('mc-svg');
    var block = DATA.mcnemar[mcSubset + '_r' + mcK];
    var rows = block.rows.slice().sort(function (a, b) { return (b.wins - b.losses) - (a.wins - a.losses); });
    var W = 680, padL = 210, padR = 30, padT = 24, row = 46, H = padT + row * rows.length + 34;
    svg.setAttribute('viewBox', '0 0 ' + W + ' ' + H);
    var maxV = Math.max.apply(null, rows.map(function (r) { return Math.max(r.wins, r.losses); }));
    maxV = Math.ceil((maxV + 4) / 10) * 10;
    var mid = padL + (W - padL - padR) / 2, half = (W - padL - padR) / 2;
    function len(v) { return v / maxV * half; }
    var out = [];
    [-maxV, -maxV / 2, 0, maxV / 2, maxV].forEach(function (t) {
      var x = mid + len(t);
      out.push('<line x1="' + x + '" y1="' + (padT - 6) + '" x2="' + x + '" y2="' + (H - 28) + '" stroke="' + (t === 0 ? AXIS : GRID) + '"/>');
      out.push(text(x, H - 10, Math.abs(t), { anchor: 'middle', fill: MUTED, size: 10 }));
    });
    rows.forEach(function (r, i) {
      var m = byId[r.id], y = padT + i * row;
      var sig = r.p < 0.05;
      out.push(text(padL - 12, y + 16, esc(m.name), { anchor: 'end', weight: 600 }));
      out.push(text(padL - 12, y + 30, 'neto ' + (r.net > 0 ? '+' : '') + f1(r.net) + ' pp · p ' + (r.p < 0.001 ? '< 0,001' : '= ' + r.p.toFixed(r.p < 0.01 ? 3 : 2).replace('.', ',')),
        { anchor: 'end', fill: sig ? INK : MUTED, size: 10, weight: sig ? 700 : 400 }));
      var bw = 14, yb = y + 8;
      out.push('<rect x="' + (mid + 1) + '" y="' + yb + '" width="' + Math.max(0, len(r.wins) - 1) + '" height="' + bw + '" rx="4" fill="#2a78d6"/>');
      out.push('<rect x="' + (mid - len(r.losses)) + '" y="' + yb + '" width="' + Math.max(0, len(r.losses) - 1) + '" height="' + bw + '" rx="4" fill="#e34948"/>');
      out.push(text(mid + len(r.wins) + 5, yb + 11, r.wins, { size: 10, fill: MUTED }));
      out.push(text(mid - len(r.losses) - 5, yb + 11, r.losses, { anchor: 'end', size: 10, fill: MUTED }));
      out.push('<rect class="hit" data-id="' + r.id + '" x="0" y="' + y + '" width="' + W + '" height="' + row + '" fill="transparent"/>');
    });
    svg.innerHTML = out.join('');
    bindTips(svg, '.hit', function (el) {
      var r = block.rows.filter(function (x) { return x.id === el.getAttribute('data-id'); })[0], m = byId[r.id];
      return '<strong>' + esc(m.name) + '</strong> frente a Terra 5.6 (n=' + block.n + ', R@' + mcK + ')<br>' +
        'Acierta solo el modelo: <b>' + r.wins + '</b><br>Acierta solo Terra 5.6: <b>' + r.losses + '</b><br>' +
        'Neto: ' + (r.net > 0 ? '+' : '') + f1(r.net) + ' puntos · p = ' + r.p.toString().replace('.', ',');
    });
  }
  tabs('mc-subset-tabs', function (b) { mcSubset = b.getAttribute('data-s'); renderMc(); });
  tabs('mc-k-tabs', function (b) { mcK = b.getAttribute('data-k'); renderMc(); });

  // 4) Scatter: real-case accuracy vs latency
  var scK = 'r1';
  function renderScatter() {
    var svg = document.getElementById('scatter-svg');
    var W = 680, H = 320, padL = 52, padR = 30, padT = 18, padB = 44;
    var ys = MODELS.map(function (m) { return m.groups.realcases[scK]; });
    var y0 = Math.floor((Math.min.apply(null, ys) - 4) / 5) * 5, y1 = Math.ceil((Math.max.apply(null, ys) + 3) / 5) * 5;
    var lx0 = Math.log10(3), lx1 = Math.log10(40);
    function sx(v) { return padL + (Math.log10(v) - lx0) / (lx1 - lx0) * (W - padL - padR); }
    function sy(v) { return padT + (1 - (v - y0) / (y1 - y0)) * (H - padT - padB); }
    var out = [];
    for (var t = y0; t <= y1; t += 5) {
      out.push('<line x1="' + padL + '" y1="' + sy(t) + '" x2="' + (W - padR) + '" y2="' + sy(t) + '" stroke="' + GRID + '"/>');
      out.push(text(padL - 8, sy(t) + 4, t + ' %', { anchor: 'end', fill: MUTED, size: 10 }));
    }
    [3, 5, 10, 20, 30].forEach(function (t) {
      out.push('<line x1="' + sx(t) + '" y1="' + padT + '" x2="' + sx(t) + '" y2="' + (H - padB) + '" stroke="' + GRID + '"/>');
      out.push(text(sx(t), H - padB + 16, t + ' s', { anchor: 'middle', fill: MUTED, size: 10 }));
    });
    out.push(text(padL + (W - padL - padR) / 2, H - 6, 'Latencia mediana por caso (s, escala log)', { anchor: 'middle', fill: '#475569', size: 10.5, weight: 600 }));
    var placed = [];
    MODELS.slice().sort(function (a, b) { return a.latency - b.latency; }).forEach(function (m) {
      var cx = sx(m.latency), cy = sy(m.groups.realcases[scK]);
      out.push('<circle cx="' + cx.toFixed(1) + '" cy="' + cy.toFixed(1) + '" r="6.5" fill="' + m.color + '" stroke="#fff" stroke-width="2"/>');
      var label = esc(m.model), w = label.length * 5.6;
      var cands = [[10, 4, 'start'], [-10, 4, 'end'], [0, -12, 'middle'], [0, 19, 'middle'], [10, -9, 'start'], [-10, -9, 'end'], [10, 16, 'start'], [-10, 16, 'end']];
      var best = cands[0];
      for (var i = 0; i < cands.length; i++) {
        var c = cands[i], x1b = c[2] === 'start' ? cx + c[0] : (c[2] === 'end' ? cx + c[0] - w : cx - w / 2), y1b = cy + c[1] - 10;
        var clash = x1b < padL || x1b + w > W - padR || placed.some(function (p) { return x1b < p[2] && x1b + w > p[0] && y1b < p[3] && y1b + 12 > p[1]; });
        if (!clash) { best = c; break; }
      }
      var bx = best[2] === 'start' ? cx + best[0] : (best[2] === 'end' ? cx + best[0] - w : cx - w / 2);
      placed.push([bx, cy + best[1] - 10, bx + w, cy + best[1] + 2]);
      out.push('<text x="' + (cx + best[0]).toFixed(1) + '" y="' + (cy + best[1]).toFixed(1) + '" text-anchor="' + best[2] + '" fill="' + INK +
        '" font-size="10.5" font-weight="600" stroke="#fff" stroke-width="3" paint-order="stroke">' + label + '</text>');
      out.push('<circle class="hit" data-id="' + m.id + '" cx="' + cx.toFixed(1) + '" cy="' + cy.toFixed(1) + '" r="14" fill="transparent"/>');
    });
    svg.innerHTML = out.join('');
    bindTips(svg, '.hit', function (el) {
      var m = byId[el.getAttribute('data-id')];
      return '<strong>' + esc(m.name) + '</strong><br>R@1 casos reales: <b>' + pc(m.groups.realcases.r1) + '</b> · R@5: <b>' + pc(m.groups.realcases.r5) +
        '</b><br>Latencia mediana: ' + f1(m.latency) + ' s · opciones por caso: ' + m.options;
    });
  }
  tabs('scatter-tabs', function (b) { scK = b.getAttribute('data-k'); renderScatter(); });

  // 5) Position breakdown
  var stackG = 'realcases';
  function renderStack() {
    var rows = MODELS.slice().sort(function (a, b) { return b.groups[stackG].r1 - a.groups[stackG].r1; });
    var el = document.getElementById('stack-container');
    el.innerHTML = rows.map(function (m) {
      var g = m.groups[stackG], n = g.n;
      var segs = [[g.p1, '#1c5cab'], [g.p23, '#3987e5'], [g.p45, '#86b6ef'], [g.p6p, '#b7d3f6']];
      return '<div class="stack-row" data-id="' + m.id + '"><div class="stack-label"><span class="dot" style="background:' + m.color + '"></span> ' + esc(m.name) + '</div>' +
        '<div class="stack-track">' + segs.filter(function (s) { return s[0] > 0; }).map(function (s) {
          return '<div class="stack-seg" style="width:' + (s[0] / n * 100).toFixed(2) + '%;background:' + s[1] + '"></div>';
        }).join('') + '</div><div class="stack-val">R@1 ' + f1(g.r1) + ' · R@5 ' + f1(g.r5) + '</div></div>';
    }).join('');
    Array.prototype.forEach.call(el.querySelectorAll('.stack-row'), function (row) {
      row.addEventListener('mousemove', function (e) {
        var m = byId[row.getAttribute('data-id')], g = m.groups[stackG];
        showTip(e, '<strong>' + esc(m.name) + '</strong> (n=' + g.n + ')<br>P1: <b>' + g.p1 + '</b> → R@1 ' + pc(g.r1) +
          '<br>P2–P3: +' + g.p23 + ' → R@3 ' + pc(g.r3) + '<br>P4–P5: +' + g.p45 + ' → R@5 ' + pc(g.r5) +
          (g.p6p ? '<br>P6 o más: +' + g.p6p : '') + '<br>Sin acierto: ' + (g.n - g.p1 - g.p23 - g.p45 - g.p6p));
      });
      row.addEventListener('mouseleave', hideTip);
    });
  }
  tabs('stack-tabs', function (b) { stackG = b.getAttribute('data-g'); renderStack(); });

  // 6) Live cases by month and model cutoffs
  function renderTimeline() {
    var svg = document.getElementById('timeline-svg');
    var months = ['2026-01', '2026-02', '2026-03', '2026-04', '2026-05', '2026-06', '2026-07', '2026-08', '2026-09', '2026-10'];
    var names = ['ene', 'feb', 'mar', 'abr', 'may', 'jun', 'jul', 'ago', 'sep', 'oct'];
    var W = 680, H = 300, padL = 44, padR = 20, padT = 70, padB = 40;
    var counts = months.map(function (m) { return DATA.liveMonths.firstPublic[m] || 0; });
    var maxC = Math.ceil(Math.max.apply(null, counts) / 10) * 10;
    var slot = (W - padL - padR) / months.length;
    function sy(v) { return padT + (1 - v / maxC) * (H - padT - padB); }
    var out = [];
    for (var t = 0; t <= maxC; t += 10) {
      out.push('<line x1="' + padL + '" y1="' + sy(t) + '" x2="' + (W - padR) + '" y2="' + sy(t) + '" stroke="' + GRID + '"/>');
      out.push(text(padL - 8, sy(t) + 4, t, { anchor: 'end', fill: MUTED, size: 10 }));
    }
    months.forEach(function (m, i) {
      var c = counts[i], x = padL + i * slot + 6, w = slot - 12;
      if (c > 0) out.push('<rect class="hit-bar" data-m="' + m + '" x="' + x + '" y="' + sy(c) + '" width="' + w + '" height="' + (sy(0) - sy(c)) + '" rx="4" fill="#64748b"/>');
      if (c > 0) out.push(text(x + w / 2, sy(c) - 5, c, { anchor: 'middle', fill: MUTED, size: 10 }));
      out.push(text(x + w / 2, H - padB + 16, names[i], { anchor: 'middle', fill: MUTED, size: 10.5 }));
    });
    function monthEnd(cut) { var i = months.indexOf(cut); return i < 0 ? null : padL + (i + 1) * slot; }
    var xLive = monthEnd('2026-06');
    out.unshift('<rect x="' + xLive + '" y="' + (padT - 4) + '" width="' + (W - padR - xLive) + '" height="' + (sy(0) - padT + 4) + '" fill="#f1f5f9"/>');
    out.push(text(W - padR - 6, padT + 10, 'Entrada en PubMed del bloque live (desde 1-jul)', { anchor: 'end', size: 10, fill: '#475569', weight: 600 }));
    var cuts = MODELS.filter(function (m) { return monthEnd(m.cutoff) !== null; }).sort(function (a, b) { return a.cutoff < b.cutoff ? -1 : 1; });
    var labels = [];
    cuts.forEach(function (m, lvl) {
      var x = monthEnd(m.cutoff);
      var yLab = 14 + lvl * 14;
      out.push('<line x1="' + x + '" y1="' + (yLab + 4) + '" x2="' + x + '" y2="' + sy(0) + '" stroke="' + m.color + '" stroke-width="2.5"/>');
      out.push('<circle cx="' + x + '" cy="' + (yLab - 3) + '" r="4" fill="' + m.color + '"/>');
      labels.push('<text x="' + (x - 7) + '" y="' + (yLab + 1) + '" text-anchor="end" fill="' + INK + '" font-size="10" font-weight="600" ' +
        'stroke="#fff" stroke-width="3" paint-order="stroke">' + esc(m.model) + ' (corte ' + m.cutoff + ')</text>');
    });
    out = out.concat(labels);
    svg.innerHTML = out.join('');
    bindTips(svg, '.hit-bar', function (el) {
      var m = el.getAttribute('data-m');
      var seen = MODELS.filter(function (x) { return x.cutoff && x.cutoff >= m; }).map(function (x) { return esc(x.model); });
      return '<strong>' + m + '</strong><br>' + DATA.liveMonths.firstPublic[m] + ' casos publicados por primera vez ese mes<br>' +
        (seen.length ? 'Dentro del corte de: ' + seen.join(', ') : 'Después del corte de todos los modelos');
    });
  }

  // 7) HPO grouped bars
  var hpoK = 'r1';
  function renderHpo() {
    var svg = document.getElementById('hpo-svg');
    var rows = DATA.hpo.concat([DATA.hpoTotal]);
    var series = [['v4', '#94a3b8', 'V4 strict'], ['v5orig', '#86b6ef', 'V5, gold con gen'], ['v5v2', '#1c5cab', 'V5, gold con gen o sin gen']];
    var W = 680, H = 320, padL = 44, padR = 16, padT = 20, padB = 44;
    var maxV = 80;
    var slot = (W - padL - padR) / rows.length, bw = (slot - 22) / 3;
    function sy(v) { return padT + (1 - v / maxV) * (H - padT - padB); }
    var out = [];
    for (var t = 0; t <= maxV; t += 20) {
      out.push('<line x1="' + padL + '" y1="' + sy(t) + '" x2="' + (W - padR) + '" y2="' + sy(t) + '" stroke="' + (t === 0 ? AXIS : GRID) + '"/>');
      out.push(text(padL - 8, sy(t) + 4, t + ' %', { anchor: 'end', fill: MUTED, size: 10 }));
    }
    rows.forEach(function (r, i) {
      var x0 = padL + i * slot + 11;
      series.forEach(function (s, j) {
        var v = r[s[0]][hpoK], x = x0 + j * bw;
        out.push('<rect class="hit-bar" data-i="' + i + '" x="' + (x + 1).toFixed(1) + '" y="' + sy(v).toFixed(1) + '" width="' + (bw - 2).toFixed(1) +
          '" height="' + (sy(0) - sy(v)).toFixed(1) + '" rx="3" fill="' + s[1] + '"/>');
        if (r.label === 'Total' || r.key === 'ddd_hpo' || r.key === 'lirical_hpo') {
          out.push(text(x + bw / 2, sy(v) - 4, Math.round(v), { anchor: 'middle', size: 9.5, fill: j === 2 ? INK : MUTED, weight: j === 2 ? 700 : 400 }));
        }
      });
      out.push(text(x0 + bw * 1.5, H - padB + 16, r.label, { anchor: 'middle', fill: r.label === 'Total' ? INK : MUTED, size: 10.5, weight: r.label === 'Total' ? 700 : 400 }));
      out.push(text(x0 + bw * 1.5, H - padB + 29, 'n=' + r.n.toLocaleString('es-ES'), { anchor: 'middle', fill: MUTED, size: 9 }));
    });
    svg.innerHTML = out.join('');
    bindTips(svg, '.hit-bar', function (el) {
      var r = rows[+el.getAttribute('data-i')], k = hpoK === 'r1' ? 'R@1' : 'R@5';
      return '<strong>' + r.label + '</strong> (n=' + r.n.toLocaleString('es-ES') + ', ' + r.nClinical.toLocaleString('es-ES') + ' con nombre sin gen)<br>' +
        series.map(function (s) { return s[2] + ': <b>' + pc(r[s[0]][hpoK]) + '</b>'; }).join('<br>') + '<br>' + k + ' estricta';
    });
  }
  tabs('hpo-tabs', function (b) { hpoK = b.getAttribute('data-k'); renderHpo(); });

  // 8) Same lists, several judges
  var judgeK = 'r1';
  function renderJudges() {
    var J = DATA.judges;
    var svg = document.getElementById('judge-svg');
    if (!J || !svg) return;
    var block = J.recall['realcases_' + judgeK];
    var W = 680, padL = 170, padR = 30, padT = 20, row = 44, H = padT + row * J.models.length + 36;
    svg.setAttribute('viewBox', '0 0 ' + W + ' ' + H);
    var vals = [];
    J.judges.forEach(function (j) { J.models.forEach(function (m) { vals.push(block.values[j][m]); }); });
    var x0 = Math.floor((Math.min.apply(null, vals) - 3) / 5) * 5, x1 = Math.ceil((Math.max.apply(null, vals) + 3) / 5) * 5;
    function sx(v) { return padL + (v - x0) / (x1 - x0) * (W - padL - padR); }
    var MARK = {
      'gemini-2.5-pro': function (x, y) { return '<circle cx="' + x + '" cy="' + y + '" r="6.5" fill="#1e293b" stroke="#fff" stroke-width="2"/>'; },
      'gemini-3.8-flash': function (x, y) { return '<rect x="' + (x - 5) + '" y="' + (y - 5) + '" width="10" height="10" transform="rotate(45 ' + x + ' ' + y + ')" fill="#fff" stroke="#1e293b" stroke-width="2"/>'; },
      'gemini-2.5-flash': function (x, y) { return '<rect x="' + (x - 4.5) + '" y="' + (y - 4.5) + '" width="9" height="9" fill="#94a3b8" stroke="#fff" stroke-width="1.5"/>'; },
      'claude-opus-5-5': function (x, y) { return '<path d="M' + x + ' ' + (y - 6) + ' L' + (x + 6) + ' ' + (y + 5) + ' L' + (x - 6) + ' ' + (y + 5) + ' Z" fill="#eb6834" stroke="#fff" stroke-width="1.5"/>'; }
    };
    var out = [];
    for (var t = x0; t <= x1; t += 5) {
      out.push('<line x1="' + sx(t) + '" y1="' + (padT - 6) + '" x2="' + sx(t) + '" y2="' + (H - 30) + '" stroke="' + GRID + '"/>');
      out.push(text(sx(t), H - 12, t + ' %', { anchor: 'middle', fill: MUTED, size: 10.5 }));
    }
    block.orders['gemini-2.5-pro'].forEach(function (m, i) {
      var y = padT + i * row + row / 2;
      var xs = J.judges.map(function (j) { return sx(block.values[j][m]); });
      out.push('<line x1="' + Math.min.apply(null, xs) + '" y1="' + y + '" x2="' + Math.max.apply(null, xs) + '" y2="' + y + '" stroke="' + J.colors[m] + '" stroke-width="3" opacity="0.5"/>');
      out.push('<circle cx="' + (padL - 150) + '" cy="' + y + '" r="5" fill="' + J.colors[m] + '"/>');
      out.push(text(padL - 140, y + 4, esc(m), { weight: 600 }));
      J.judges.slice().reverse().forEach(function (j) { if (MARK[j]) out.push(MARK[j](sx(block.values[j][m]), y)); });
      out.push('<rect class="hit" data-m="' + esc(m) + '" x="0" y="' + (y - row / 2) + '" width="' + W + '" height="' + row + '" fill="transparent"/>');
    });
    svg.innerHTML = out.join('');
    bindTips(svg, '.hit', function (el) {
      var m = el.getAttribute('data-m');
      return '<strong>' + esc(m) + '</strong> · casos reales, R@' + judgeK.slice(1) + ' estricta<br>' +
        J.judges.map(function (j) { return esc(j) + ': <b>' + pc(block.values[j][m]) + '</b>'; }).join('<br>');
    });
  }
  if (document.getElementById('judge-tabs')) {
    tabs('judge-tabs', function (b) { judgeK = b.getAttribute('data-k'); renderJudges(); });
  }

  // Dot rows for the newer sections: one row per item, one dot per value; hollow dots are the «before» value.
  // Two-dot rows get a value label on each side; rows with more dots rely on the tooltip and the table below.
  function renderDots(svgId, rows, tip) {
    var svg = document.getElementById(svgId);
    if (!svg || !rows.length) return;
    var W = 680, padL = 200, padR = 58, padT = 22, row = 38, H = padT + row * rows.length + 30;
    svg.setAttribute('viewBox', '0 0 ' + W + ' ' + H);
    var vals = [];
    rows.forEach(function (r) { r.points.forEach(function (p) { if (p.value != null) vals.push(p.value); }); });
    var x0 = Math.max(0, Math.floor((Math.min.apply(null, vals) - 4) / 10) * 10);
    var x1 = Math.min(100, Math.ceil((Math.max.apply(null, vals) + 4) / 10) * 10);
    function sx(v) { return padL + (v - x0) / (x1 - x0) * (W - padL - padR); }
    var out = [];
    for (var t = x0; t <= x1; t += 10) {
      out.push('<line x1="' + sx(t) + '" y1="' + (padT - 8) + '" x2="' + sx(t) + '" y2="' + (H - 26) + '" stroke="' + GRID + '"/>');
      out.push(text(sx(t), H - 10, t + ' %', { anchor: 'middle', fill: MUTED, size: 10.5 }));
    }
    rows.forEach(function (r, i) {
      var y = padT + i * row + row / 2;
      if (r.total) out.push('<line x1="12" y1="' + (y - row / 2) + '" x2="' + (W - 12) + '" y2="' + (y - row / 2) + '" stroke="' + AXIS + '"/>');
      out.push(text(padL - 16, y + 4, esc(r.label), { anchor: 'end', weight: r.total ? 700 : 600 }));
      var pts = r.points.filter(function (p) { return p.value != null; });
      var lo = Math.min.apply(null, pts.map(function (p) { return p.value; }));
      var hi = Math.max.apply(null, pts.map(function (p) { return p.value; }));
      out.push('<line x1="' + sx(lo) + '" y1="' + y + '" x2="' + sx(hi) + '" y2="' + y + '" stroke="' + (r.line || AXIS) + '" stroke-width="2" opacity="0.6"/>');
      pts.forEach(function (p) {
        out.push(p.hollow ? '<circle cx="' + sx(p.value) + '" cy="' + y + '" r="6" fill="#fff" stroke="' + p.color + '" stroke-width="2.5"/>'
                          : '<circle cx="' + sx(p.value) + '" cy="' + y + '" r="6.5" fill="' + p.color + '" stroke="#fff" stroke-width="2"/>');
      });
      if (pts.length === 2) {
        var a = pts[0].value <= pts[1].value ? pts[0] : pts[1], b = a === pts[0] ? pts[1] : pts[0];
        out.push(text(sx(a.value) - 11, y + 4, pc(a.value), { anchor: 'end', size: 10.5, fill: a.hollow ? MUTED : INK, weight: a.hollow ? null : 700 }));
        out.push(text(sx(b.value) + 11, y + 4, pc(b.value), { anchor: 'start', size: 10.5, fill: b.hollow ? MUTED : INK, weight: b.hollow ? null : 700 }));
      }
      out.push('<rect class="hit" data-i="' + i + '" x="0" y="' + (y - row / 2) + '" width="' + W + '" height="' + row + '" fill="transparent"/>');
    });
    svg.innerHTML = out.join('');
    bindTips(svg, '.hit', function (el) { return tip(rows[+el.getAttribute('data-i')]); });
  }
  function kLabel(k) { return k === 'r1' ? 'R@1' : 'R@5'; }
  function pTxt(t) { return t.wins + ' / ' + t.losses + ', p ' + (t.p < 0.001 ? '&lt; 0,001' : '= ' + t.p.toFixed(3).replace('.', ',')); }
  function hpoRows(rows, total, models) {
    return rows.concat(total ? [Object.assign({ total: true }, total)] : []);
  }
  var HPO_COLOR = { terra: byId.terra56.color, sol: byId.sol61.color, opus: byId.opus5.color };
  var HPO_NAME = { terra: 'Terra 5.6', sol: 'gpt-6.1-sol', opus: 'Claude Opus 5' };

  // Sol vs Terra on HPO v2, by dataset
  var hpoSolK = 'r1';
  function renderHpoSol() {
    var s = DATA.hpoSol;
    if (!s || !s.rows || !s.rows.length) return;
    var rows = hpoRows(s.rows, s.total).map(function (r) {
      return { label: r.label + ' · ' + r.n, total: r.total, src: r,
               points: ['terra', 'sol'].map(function (m) { return { value: r[m][hpoSolK], color: HPO_COLOR[m] }; }) };
    });
    renderDots('hposol-svg', rows, function (row) {
      var r = row.src;
      return '<strong>' + esc(r.label) + '</strong> (' + r.n + ' casos)<br>' + kLabel(hpoSolK) + ' Terra 5.6: <b>' + pc(r.terra[hpoSolK]) +
        '</b><br>' + kLabel(hpoSolK) + ' gpt-6.1-sol: <b>' + pc(r.sol[hpoSolK]) + '</b><br>Sol gana / pierde: ' + pTxt(r[hpoSolK]);
    });
  }
  if (document.getElementById('hposol-tabs')) tabs('hposol-tabs', function (b) { hpoSolK = b.getAttribute('data-k'); renderHpoSol(); });

  // Opus vs Sol vs Terra on four HPO v2 datasets
  var hpoOpusK = 'r1';
  function renderHpoOpus() {
    var s = DATA.hpoOpus;
    if (!s) return;
    var rows = hpoRows(s.rows, s.total).map(function (r) {
      return { label: r.label + ' · ' + r.n, total: r.total, src: r,
               points: ['terra', 'sol', 'opus'].map(function (m) { return { value: r[m][hpoOpusK], color: HPO_COLOR[m] }; }) };
    });
    renderDots('hpoopus-svg', rows, function (row) {
      var r = row.src;
      return '<strong>' + esc(r.label) + '</strong> (' + r.n + ' casos)<br>' + ['terra', 'sol', 'opus'].map(function (m) {
        return kLabel(hpoOpusK) + ' ' + HPO_NAME[m] + ': <b>' + pc(r[m][hpoOpusK]) + '</b>';
      }).join('<br>') + (r[hpoOpusK] ? '<br>Sol frente a Opus: ' + pTxt(r[hpoOpusK]) : '');
    });
  }
  if (document.getElementById('hpoopus-tabs')) tabs('hpoopus-tabs', function (b) { hpoOpusK = b.getAttribute('data-k'); renderHpoOpus(); });

  // sermas prompt: Sol vs Terra by dataset, for either prompt
  var sermasK = 'r1', sermasP = 'sermas';
  function renderSermas() {
    var s = DATA.hpoSermas;
    if (!s || !s.rows) return;
    var rows = s.rows.map(function (r) {
      return { label: r.label + ' · ' + r.n, total: r.label === 'Total', src: r,
               points: ['terra', 'sol'].map(function (m) { return { value: r[sermasP][m][sermasK], color: HPO_COLOR[m] }; }) };
    });
    renderDots('sermas-svg', rows, function (row) {
      var r = row.src, t = r[sermasP + 'R' + sermasK.slice(1)];
      return '<strong>' + esc(r.label) + '</strong> (' + r.n + ' casos) · prompt de ' + (sermasP === 'sermas' ? 'sermas' : 'DxGPT') + '<br>' +
        kLabel(sermasK) + ' Terra 5.6: <b>' + pc(r[sermasP].terra[sermasK]) + '</b><br>' + kLabel(sermasK) + ' gpt-6.1-sol: <b>' +
        pc(r[sermasP].sol[sermasK]) + '</b><br>Sol gana / pierde: ' + pTxt(t);
    });
  }
  if (document.getElementById('sermas-tabs')) {
    tabs('sermas-tabs', function (b) { sermasK = b.getAttribute('data-k'); renderSermas(); });
    tabs('sermas-ptabs', function (b) { sermasP = b.getAttribute('data-k'); renderSermas(); });
  }

  // «N» vs «5»: before / after per model and group
  var n5K = 'r1';
  var N5_GROUPS = [['realcases', 'casos reales'], ['realRare', 'raras reales'], ['realCommon', 'no raras reales']];
  function renderN5() {
    if (!DATA.n5 || !DATA.n5.length) return;
    var rows = [];
    DATA.n5.forEach(function (m) {
      N5_GROUPS.forEach(function (g) {
        var x = m.groups[g[0]];
        rows.push({ label: m.name.replace(' low', '') + ' · ' + g[1], line: m.color, src: x, model: m.name, group: g[1],
                    points: [{ value: x.base[n5K], color: m.color, hollow: true }, { value: x.five[n5K], color: m.color }] });
      });
    });
    renderDots('n5-svg', rows, function (row) {
      var x = row.src;
      return '<strong>' + esc(row.model) + '</strong> · ' + row.group + ' (' + x.n + ' casos)<br>' + kLabel(n5K) + ' con «N»: <b>' +
        pc(x.base[n5K]) + '</b><br>' + kLabel(n5K) + ' con «5»: <b>' + pc(x.five[n5K]) + '</b><br>«5» gana / pierde: ' + pTxt(x[n5K]);
    });
  }
  if (document.getElementById('n5-tabs')) tabs('n5-tabs', function (b) { n5K = b.getAttribute('data-k'); renderN5(); });

  // graded_v2 vs graded_v3 per model
  var gv3G = 'realcases';
  function renderGradedV3() {
    var s = DATA.gradedV3;
    if (!s) return;
    var rows = s.models.slice().sort(function (a, b) { return b.groups[gv3G].v3.r1 - a.groups[gv3G].v3.r1; }).map(function (m) {
      var g = m.groups[gv3G];
      return { label: m.name.replace(' low', ''), line: m.color, src: g, model: m.name,
               points: [{ value: g.v2.r1, color: m.color, hollow: true }, { value: g.v3.r1, color: m.color }] };
    });
    renderDots('gradedv3-svg', rows, function (row) {
      var g = row.src;
      return '<strong>' + esc(row.model) + '</strong> (' + g.n + ' casos)<br>R@1 con graded_v2: <b>' + pc(g.v2.r1) + '</b><br>R@1 con graded_v3: <b>' +
        pc(g.v3.r1) + '</b><br>v3 gana / pierde: ' + pTxt(g.r1);
    });
  }
  if (document.getElementById('gradedv3-tabs')) tabs('gradedv3-tabs', function (b) { gv3G = b.getAttribute('data-k'); renderGradedV3(); });

  // Gemini 2.5 Pro vs Gemini 3.8 Flash, both with graded_v3
  var bridgeG = 'realcases';
  function renderBridge() {
    var s = DATA.judgeBridge;
    if (!s) return;
    var rows = s.models.slice().sort(function (a, b) { return b.groups[bridgeG].flash.r1 - a.groups[bridgeG].flash.r1; }).map(function (m) {
      var g = m.groups[bridgeG];
      return { label: m.name.replace(' low', ''), line: m.color, src: g, model: m.name,
               points: [{ value: g.pro.r1, color: m.color, hollow: true }, { value: g.flash.r1, color: m.color }] };
    });
    renderDots('bridge-svg', rows, function (row) {
      var g = row.src;
      return '<strong>' + esc(row.model) + '</strong> (' + g.n + ' casos)<br>R@1 con Gemini 2.5 Pro: <b>' + pc(g.pro.r1) +
        '</b><br>R@1 con Gemini 3.8 Flash: <b>' + pc(g.flash.r1) + '</b><br>Flash gana / pierde: ' + pTxt(g.r1);
    });
  }
  if (document.getElementById('bridge-tabs')) tabs('bridge-tabs', function (b) { bridgeG = b.getAttribute('data-k'); renderBridge(); });

  // MedReaMM: Terra «5» vs Sol «5» on the same Server build
  function renderMedreamm() {
    var s = DATA.medreamm;
    if (!s) return;
    var arm = {};
    s.arms.forEach(function (a) { arm[a.key] = a; });
    var rows = [['r1', 'R@1'], ['r3', 'R@3'], ['r5', 'R@5']].map(function (k) {
      return { label: k[1], line: '#94a3b8', k: k,
               points: [{ value: arm.terra5[k[0]], color: s.colors.terra5 }, { value: arm.sol5[k[0]], color: s.colors.sol5 }] };
    });
    renderDots('medreamm-svg', rows, function (row) {
      return '<strong>' + row.k[1] + '</strong> (' + s.n + ' casos)<br>Terra 5.6 «5»: <b>' + pc(arm.terra5[row.k[0]]) +
        '</b><br>gpt-6.1-sol «5»: <b>' + pc(arm.sol5[row.k[0]]) + '</b><br>Terra 5.6 «N» (24-sep): ' + pc(arm.terraN[row.k[0]]);
    });
  }

  // narrative_v2: v0.1 gold vs v0.2 gold on the same lists
  var v02G = 'realcases';
  function renderV02() {
    var s = DATA.v02;
    if (!s) return;
    var rows = s.models.slice().sort(function (a, b) { return b.groups[v02G].v02.r1 - a.groups[v02G].v02.r1; }).map(function (m) {
      var g = m.groups[v02G];
      return { label: m.name.replace(' low', ''), line: m.color, src: g, model: m.name,
               points: [{ value: g.v01.r1, color: m.color, hollow: true }, { value: g.v02.r1, color: m.color }] };
    });
    renderDots('v02-svg', rows, function (row) {
      var g = row.src;
      return '<strong>' + esc(row.model) + '</strong> (' + g.n + ' casos)<br>R@1 con el gold v0.1: <b>' + pc(g.v01.r1) +
        '</b><br>R@1 con el gold v0.2: <b>' + pc(g.v02.r1) + '</b><br>v0.2 gana / pierde: ' + pTxt(g.r1);
    });
  }
  if (document.getElementById('v02-tabs')) tabs('v02-tabs', function (b) { v02G = b.getAttribute('data-k'); renderV02(); });

  renderV02();
  renderMedreamm();
  renderBridge();
  renderHpoSol();
  renderHpoOpus();
  renderSermas();
  renderN5();
  renderGradedV3();
  renderJudges();
  renderDumbbell();
  renderHeat();
  renderMc();
  renderScatter();
  renderStack();
  renderTimeline();
  renderHpo();
})();
'''


# Index at the top of the report: groups of sections, in this order, by words in their titles
TOC_GROUPS = [
    ('Resultados actuales (evaluador V5, juez Gemini 3.8 Flash)', ('línea base oficial', 'modelos más', 'HPO v3', 'Con imágenes')),
    ('narrative_v2 v0.1 y otras pruebas', ()),
    ('Jueces', ('Prueba de jueces', 'Punto 6')),
    ('Raras HPO v2 y pruebas', ('Raras HPO v2', 'Prompt de sermas')),
    ('Histórico', ('Serie histórica',)),
]
TOC_CSS = """<style>
  html { scroll-behavior: smooth; }
  .section { scroll-margin-top: 12px; }
  .toc { background: #fff; border: 1px solid #e2e8f0; border-radius: 14px; padding: 18px 22px; margin: 0 0 22px; }
  .toc-head { font-size: 1.05rem; font-weight: 700; margin-bottom: 10px; }
  .toc-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(270px, 1fr)); gap: 14px 26px; }
  .toc-title { font-size: 0.74rem; font-weight: 700; text-transform: uppercase; letter-spacing: 0.04em; color: #475569; margin-bottom: 4px; }
  .toc ol { margin: 0; padding-left: 20px; }
  .toc li { font-size: 0.86rem; margin: 3px 0; line-height: 1.35; }
  .toc a { color: #1d4ed8; text-decoration: none; }
  .toc a:hover { text-decoration: underline; }
  .toc-back { position: fixed; right: 16px; bottom: 16px; z-index: 50; background: #0f172a; color: #fff; padding: 8px 14px;
    border-radius: 999px; font-size: 0.8rem; font-weight: 600; text-decoration: none; box-shadow: 0 4px 14px rgba(15, 23, 42, 0.25); }
  .toc-back:hover { background: #1e293b; }
</style>"""


def add_toc(page):
    """Give every section an id and put a grouped index at the top, plus a fixed button back to it."""
    sections = []

    def tag(match):
        sid = f'sec-{len(sections) + 1}'
        sections.append((sid, html.unescape(re.sub(r'<[^>]+>', '', match.group(2))).strip()))
        return f'<div class="section" id="{sid}">{match.group(1)}<div class="section-title">{match.group(2)}</div>'

    page = re.sub(r'<div class="section">(\s*)<div class="section-title">(.*?)</div>', tag, page, flags=re.S)
    other = TOC_GROUPS[1][0]
    groups = {name: [] for name, _ in TOC_GROUPS}
    for sid, title in sections:
        groups[next((name for name, keys in TOC_GROUPS if any(k in title for k in keys)), other)].append((sid, title))
    items = ''.join(
        f'<div class="toc-group"><div class="toc-title">{html.escape(name)}</div><ol>'
        + ''.join(f'<li><a href="#{sid}">{html.escape(title)}</a></li>' for sid, title in groups[name]) + '</ol></div>'
        for name, _ in TOC_GROUPS if groups[name])
    toc = f'<nav class="toc" id="indice" aria-label="Índice"><div class="toc-head">Índice</div><div class="toc-grid">{items}</div></nav>'
    page = page.replace('<div class="container">', '<div class="container">' + chr(10) + toc, 1)
    page = page.replace('</body>', '<a class="toc-back" href="#indice">↑ Índice</a>' + chr(10) + '</body>', 1)
    return page.replace('</head>', TOC_CSS + chr(10) + '</head>', 1)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', default=os.path.join(EVAL_ROOT, 'docs', 'benchmark-report-v5.html'))
    args = parser.parse_args()
    data = collect()
    with open(args.output, 'w', encoding='utf-8') as f:
        f.write(add_toc(build_html(data)))
    print(f'Wrote {args.output}')


if __name__ == '__main__':
    main()
