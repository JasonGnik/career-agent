"""One private provider ledger for every isolated worker and every revision."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import sqlite3


CAP = 5.85


def spend(root: Path):
    path = root / 'meter' / 'application.db'
    if not path.exists():
        return {'actual': 0, 'held': 0, 'reservations': 0}
    with sqlite3.connect(f'file:{path}?mode=ro', uri=True) as db:
        actual, held, n = db.execute("""SELECT coalesce(sum(actual),0),
            coalesce(sum(CASE WHEN actual IS NULL THEN reserved ELSE 0 END),0), count(*) FROM charges""").fetchone()
    return dict(actual=actual, held=held, reservations=n)


def configure(data: Path, root: Path):
    """Called once per child, before preparing any card. No credentials in the cache."""
    from career_agent import config
    from career_agent.store import Store
    from career_agent import answer_fill, providers

    source = Path(os.environ['READINESS_PROVIDER'])
    cfg = config.provider_settings(source.parent)
    if source.name != 'provider.json' or config.model_provider(cfg) != 'anthropic':
        raise ValueError('Expected an Anthropic provider file')
    os.environ.update(CAREER_CONFIG_ENV_ONLY='1', CAREER_DATA_DIR=str(data))
    for key in ('ANTHROPIC_API_KEY', 'CAREER_MODEL_PROVIDER', 'CAREER_RUN_CAP_USD',
                'CAREER_TOTAL_CAP_USD', 'CAREER_INPUT_USD_PER_MTOK', 'CAREER_OUTPUT_USD_PER_MTOK'):
        os.environ[key] = str(cfg[key])
    if not config.readiness()['ready'] or not config.answer_provider():
        raise ValueError('Provider not ready for both drafting paths')

    meter = Store(root / 'meter')
    reserve, settle = Store.reserve, Store.settle
    ledger_ids = {}

    def reserve_both(store, scope, run_id, amount, total_cap, run_cap):
        charge = reserve(store, scope, run_id, amount, total_cap, run_cap)
        try:
            ledger_ids[charge] = reserve(meter, scope, run_id, amount, CAP, run_cap)
        except Exception:
            Path('budget-denied').touch()
            settle(store, scope, charge, 0)
            raise
        return charge

    def settle_both(store, scope, charge_id, actual):
        settle(meter, scope, ledger_ids[charge_id], actual)
        settle(store, scope, charge_id, actual)

    Store.reserve, Store.settle = reserve_both, settle_both
    # Include all backend Python sources, so a draft-code change always invalidates reuse.
    digest = hashlib.sha256()
    package = Path(config.__file__).parent
    for path in sorted(package.rglob('*.py')):
        digest.update(str(path.relative_to(package)).encode())
        digest.update(path.read_bytes())
    cache = root / 'replies' / digest.hexdigest()
    cache.mkdir(mode=0o700, parents=True, exist_ok=True)

    def cached(key, compute):
        ident = hashlib.sha256(json.dumps(key, ensure_ascii=False).encode()).hexdigest()
        path = cache / ident
        with path.with_suffix('.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if path.exists():
                return json.loads(path.read_text())
            value = compute()
            tmp = path.with_suffix('.tmp')
            tmp.write_text(json.dumps(value))
            tmp.replace(path)
            return value

    generate = providers.PaidProvider.generate
    request_answers = answer_fill.request_answers

    def writing(provider, messages, tools, system, **options):
        key = ['writing', provider.name, provider.model, messages, tools, system, options]
        reply = None

        def compute():
            nonlocal reply
            reply = generate(provider, messages, tools, system, **options)
            return dict(blocks=reply.blocks, stop_reason=reply.stop_reason)

        result = cached(key, compute)
        return reply if reply is not None else providers.ModelReply(**result)

    def factual(*args, api_key, **options):
        usage = dict(input_tokens=0, output_tokens=0)

        def compute():
            nonlocal usage
            answers, usage = request_answers(*args, api_key=api_key, **options)
            return [a.model_dump() for a in answers]

        answers = cached(['factual', args, options], compute)
        return [answer_fill.Proposal.model_validate(a) for a in answers], usage

    providers.PaidProvider.generate = writing
    answer_fill.request_answers = factual
