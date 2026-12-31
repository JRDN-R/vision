"""Verified exact-model overrides, separate from Vision's fallback safety policy.

The model-list API returns IDs, not parameter schemas. Never label an unknown
snapshot's inherited app cap as a verified provider maximum.
"""
import json
from pathlib import Path
import re

REGISTRY = json.loads(Path(__file__).with_name('model-parameters.json').read_text(encoding='utf-8'))
ASTRA_63 = 'gpt-6.3-astra'
ASTRA_OPTIONS = {name: REGISTRY['models'][ASTRA_63][key] for name, key in (
    ('serviceTier', 'serviceTiers'), ('textFormat', 'textFormats'), ('summary', 'summaries'))}
VARIABLE_NAME = r'[A-Za-z_][A-Za-z0-9_]{0,31}'
PLACEHOLDER = re.compile(r'\{\{[ \t]*(' + VARIABLE_NAME + r')[ \t]*\}\}')


def validate_variables(variables):
    if not isinstance(variables, dict) or len(variables) > 12:
        raise ValueError('Use up to 12 named variables.')
    for name, value in variables.items():
        if not isinstance(name, str) or not re.fullmatch(VARIABLE_NAME, name):
            raise ValueError('Variable names use up to 32 letters, digits or underscores and cannot start with a digit.')
        if not isinstance(value, str) or len(value) > 500 or re.search(r'[\0\ud800-\udfff]', value):
            raise ValueError('Use text up to 500 characters per variable.')


def expand_message(message, variables):
    """Substitute once in the user's message only. Unknown placeholders stay literal."""
    expanded = PLACEHOLDER.sub(lambda match: variables.get(match[1], match[0]), message)
    if len(expanded) > 50000:
        raise ValueError('Shorten your prompt or variables to fit 50,000 characters after substitution.')
    return expanded


def profile(model):
    return REGISTRY['models'].get(model)


def output_limit(model):
    known = profile(model)
    if known:
        return known['maxOutput']
    return 128000 if re.match(r'^(?:gpt-6(?:[.-]|$)|gpt-5\.6(?:[.-]|$))', str(model or '')) else 64000


def validate_parameters(model, options, limit):
    if isinstance(limit, bool) or not isinstance(limit, int) or not 512 <= limit <= output_limit(model):
        raise ValueError(f'Choose an output limit from 512 to {output_limit(model):,} for this model. No output budget was silently reduced.')
    known = profile(model)
    if options.get('saveToPC') and (not options.get('codeInterpreter') or (known or {}).get('localProfile')):
        raise ValueError('Saving to AI Output requires a hosted model with Code & files enabled.')
    mode = options.get('mode', 'auto')
    if model != ASTRA_63 and (mode == 'persistent' or options.get('variables') or
                              any(options.get(key, 'auto') != 'auto' for key in ASTRA_OPTIONS)):
        raise ValueError('These advanced settings require Astra 6.3.')
    if not known:
        return  # Existing unreviewed model IDs remain explicit, not falsely verified.
    if options.get('effort', 'auto') not in known['efforts']:
        raise ValueError('This model does not support the selected thinking effort.')
    if mode not in known.get('modes', ('auto', 'standard', 'pro') if known['pro'] else ('auto',)):
        raise ValueError('This model does not accept the standard/pro reasoning-mode control. Choose Model default.')
    if mode == 'persistent' and options.get('effort', 'auto') != 'auto':
        raise ValueError('Choose Auto effort for persistent reasoning.')
    if options.get('verbosity', 'auto') != 'auto' and not known['verbosity']:
        raise ValueError('This model does not accept the verbosity control. Choose Model default.')
