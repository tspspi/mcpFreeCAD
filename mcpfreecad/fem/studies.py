"""Portable parameter studies with deterministic generation and resumable journals."""

from copy import deepcopy
from hashlib import sha256
from itertools import product
import json
from math import isfinite
from pathlib import Path
from time import monotonic

from .contracts import STUDY_SCHEMA, identifier, object_record, record_list
from .quantities import ContractError, standard_registry


def _encoded(value):
    return json.dumps(value, allow_nan=False, sort_keys=True, separators=(',', ':')).encode('utf-8')


def _identity(value):
    return sha256(_encoded(value)).hexdigest()


def _number(value, label):
    if type(value) not in (int, float) or not isfinite(value):
        raise ContractError(f'{label} must be a finite number.')
    return value


def _positive_integer(value, label, maximum):
    if type(value) is not int or not 1 <= value <= maximum:
        raise ContractError(f'{label} must be an integer in 1..{maximum}.')
    return value


def _parameter(variable, value):
    value = _number(value, variable['id'])
    if variable['type'] == 'integer' and type(value) is not int:
        raise ContractError(f'{variable["id"]} requires an integer.')
    if 'bounds' in variable and not variable['bounds'][0] <= value <= variable['bounds'][1]:
        raise ContractError(f'{variable["id"]} is outside its bounds.')
    if 'values' in variable and value not in variable['values']:
        raise ContractError(f'{variable["id"]} is outside its discrete values.')
    return float(value) if variable['type'] == 'real' else value


def _candidate(spec, values):
    object_record(values, 'Candidate')
    variables = {v['id']:v for v in spec['variables']}
    if set(values) != set(variables):
        raise ContractError('Candidate parameters differ from the declared variables.')
    return {name:_parameter(variable, values[name]) for name, variable in variables.items()}


def validate_study(record, registry=None):
    """Normalize and validate a portable numeric study specification."""
    registry = registry or standard_registry()
    spec = deepcopy(object_record(record, 'Study'))
    if spec.get('schema') != STUDY_SCHEMA:
        raise ContractError('Unsupported study schema.')
    identifier(spec.get('id'), 'Study ID')
    variables = record_list(spec.get('variables'), 'Study variables')
    names = set()
    if len(variables)>32 or (not variables and spec.get('generation',{}).get('method')!='explicit'):
        raise ContractError('A study requires up to 32 variables; a one-off explicit candidate may have none.')
    for variable in variables:
        name = identifier(variable.get('id'), 'Variable ID')
        if name in names or variable.get('type') not in ('real','integer'):
            raise ContractError('Invalid or repeated study variable.')
        names.add(name)
        registry.unit(variable.get('unit'))
        object_record(variable.get('target'), 'Parameter target')
        if 'bounds' in variable:
            bounds = variable['bounds']
            if (not isinstance(bounds, list) or len(bounds) != 2
                    or _number(bounds[0], 'Lower bound') > _number(bounds[1], 'Upper bound')):
                raise ContractError('Invalid parameter bounds.')
            if not isfinite(bounds[1]-bounds[0]):
                raise ContractError('Parameter bound span must be finite.')
            if variable['type'] == 'integer' and any(type(v) is not int for v in bounds):
                raise ContractError('Integer parameter bounds must be integers.')
        if 'values' in variable:
            vals = variable['values']
            if not isinstance(vals, list) or not vals or len(vals) > 10000:
                raise ContractError('Discrete parameter values must be a bounded nonempty array.')
            variable['values'] = [_parameter(variable, value) for value in vals]
            if len(set(vals)) != len(vals):
                raise ContractError('Duplicate discrete parameter value.')
        if 'bounds' not in variable and 'values' not in variable:
            raise ContractError('Parameters require bounds or discrete values.')
    generation = object_record(spec.get('generation'), 'Candidate generation')
    method = generation.get('method')
    if method == 'explicit':
        candidates = generation.get('candidates')
        if not isinstance(candidates, list) or not candidates or len(candidates) > 10000:
            raise ContractError('Explicit sequence requires 1..10000 candidates.')
        generation['candidates'] = [_candidate(spec, c) for c in candidates]
    elif method == 'grid':
        if any('values' not in v for v in variables):
            raise ContractError('Grid variables require discrete values.')
    elif method == 'coordinate_search':
        if any('bounds' not in v or 'values' in v or v['type'] != 'real' for v in variables):
            raise ContractError('Coordinate search requires bounded continuous variables.')
        generation['initial'] = _candidate(spec, generation.get('initial'))
        step = _number(generation.get('step_fraction', .25), 'Step fraction')
        minimum = _number(generation.get('minimum_step_fraction', .01), 'Minimum step')
        if not 0 < minimum <= step <= 1:
            raise ContractError('Coordinate search step fractions must be ordered in (0,1].')
        generation.update(step_fraction=step, minimum_step_fraction=minimum)
    else:
        raise ContractError('Unknown candidate generation method.')
    metrics = record_list(spec.get('metrics', []), 'Study metrics')
    metric_units = {}
    for metric in metrics:
        name = identifier(metric.get('id'), 'Metric ID')
        if name in metric_units:
            raise ContractError('Duplicate study metric.')
        metric_units[name] = registry.unit(metric.get('unit'))
        object_record(metric.get('source'), 'Metric source')
    objectives = record_list(spec.get('objectives', []), 'Study objectives')
    constraints = record_list(spec.get('constraints', []), 'Study constraints')
    for objective in objectives:
        if objective.get('direction') not in ('minimize','maximize'):
            raise ContractError('Objective direction must be minimize or maximize.')
        _check_expression(objective.get('expression'), metric_units, registry)
    for constraint in constraints:
        if constraint.get('operator') not in ('<=','>='):
            raise ContractError('Constraint operator must be <= or >=.')
        dim, kind = _check_expression(constraint.get('expression'), metric_units, registry)
        unit = registry.unit(constraint.get('unit'))
        if (dim,kind) != (unit.dimension,unit.temperature_kind):
            raise ContractError('Constraint expression and limit units differ.')
        _number(constraint.get('limit'), 'Constraint limit')
        if _number(constraint.get('violation_scale', 1.), 'Violation scale') <= 0:
            raise ContractError('Constraint violation scale must be positive.')
    if method == 'coordinate_search' and not objectives:
        raise ContractError('Coordinate search requires an objective.')
    spec.update(metrics=metrics, objectives=objectives, constraints=constraints)
    accuracy = object_record(spec.get('accuracy', {}), 'Study accuracy')
    if type(accuracy.get('require_convergence', False)) is not bool:
        raise ContractError('Convergence requirement must be boolean.')
    spec['accuracy'] = {'require_convergence': accuracy.get('require_convergence', False)}
    limits = object_record(spec.get('limits', {}), 'Study limits')
    spec['limits'] = {
        'max_evaluations': _positive_integer(limits.get('max_evaluations',100), 'Evaluation limit',10000),
        'timeout_seconds': _positive_integer(limits.get('timeout_seconds',3600), 'Study timeout',604800),
        'artifact_bytes': _positive_integer(limits.get('artifact_bytes',1024**3), 'Artifact budget',2**40),
    }
    if len(_encoded(spec)) > 2*1024*1024:
        raise ContractError('Study specification exceeds its byte budget.')
    return spec


def _check_expression(expression, units, registry, depth=0):
    if depth > 16:
        raise ContractError('Objective expression is too deeply nested.')
    expression = object_record(expression, 'Metric expression')
    if set(expression) == {'metric'}:
        unit = units.get(expression['metric'])
        if unit is None:
            raise ContractError('Expression references an unknown metric.')
        return unit.dimension, unit.temperature_kind
    if set(expression) == {'value','unit'}:
        _number(expression['value'], 'Expression constant')
        unit = registry.unit(expression['unit'])
        return unit.dimension, unit.temperature_kind
    operator = expression.get('op')
    args = expression.get('args')
    if set(expression) != {'op','args'} or not isinstance(args,list):
        raise ContractError('Invalid metric expression.')
    count = 1 if operator == 'abs' else 2
    if len(args) != count or operator not in ('abs','add','sub','mul','div'):
        raise ContractError('Unsupported expression operator or arity.')
    dims = [_check_expression(a, units, registry, depth+1) for a in args]
    if any(kind == 'absolute' for _,kind in dims):
        raise ContractError('Arithmetic on absolute temperatures requires an explicit physical transformation.')
    if operator == 'abs':
        return dims[0]
    if operator in ('add','sub'):
        if dims[0] != dims[1]:
            raise ContractError('Addition/subtraction requires matching dimensions and semantics.')
        return dims[0]
    if any(kind is not None for _,kind in dims):
        raise ContractError('Temperature arithmetic needs an explicit physical transformation.')
    return tuple(a+(b if operator == 'mul' else -b) for a,b in zip(dims[0][0],dims[1][0])),None


def _expression(expression, metrics, registry):
    if 'metric' in expression:
        record = metrics[expression['metric']]
    elif 'value' in expression:
        record = expression
    else:
        args = [_expression(a,metrics,registry) for a in expression['args']]
        op = expression['op']
        if op == 'abs':
            return abs(args[0])
        a,b = args
        if op == 'add':
            return _number(a+b,'Expression result')
        if op == 'sub':
            return _number(a-b,'Expression result')
        if op == 'mul':
            return _number(a*b,'Expression result')
        if b == 0:
            raise ContractError('Division by zero in metric expression.')
        return _number(a/b,'Expression result')
    unit = registry.unit(record['unit'])
    return _number(record['value']*unit.scale+unit.offset,'Canonical metric')


def score(spec, metrics, registry):
    """Evaluate typed metrics in SI; rank feasible candidates lexicographically."""
    if set(metrics) != {m['id'] for m in spec['metrics']}:
        raise ContractError('Candidate metrics differ from declared study metrics.')
    converted = {}
    for metric in spec['metrics']:
        value = object_record(metrics[metric['id']], 'Metric result')
        unit = metric['unit']
        converted[metric['id']] = {'unit':unit,'value':registry.convert(value.get('value'),value.get('unit'),unit)}
    objectives = [_expression(o['expression'],converted,registry) for o in spec['objectives']]
    violations = []
    for constraint in spec['constraints']:
        actual = _expression(constraint['expression'],converted,registry)
        unit = registry.unit(constraint['unit'])
        limit = constraint['limit']*unit.scale+unit.offset
        excess = actual-limit if constraint['operator'] == '<=' else limit-actual
        violations.append(max(0.,excess)/(constraint.get('violation_scale',1.)*unit.scale))
    return {'metrics':converted,'objective_values_si':objectives,'constraint_violations':violations,
            'feasible':not any(violations)}


def _rank(spec, row):
    if row['status'] != 'completed':
        return (2, float('inf'))
    values = tuple(v if objective['direction']=='minimize' else -v
                   for v,objective in zip(row['objective_values_si'],spec['objectives']))
    return (0,*values) if row['feasible'] else (1,sum(row['constraint_violations']),*values)


def _sequence(spec, rows):
    method = spec['generation']['method']
    if method == 'explicit':
        yield from spec['generation']['candidates']
    elif method == 'grid':
        names = [v['id'] for v in spec['variables']]
        for values in product(*(v['values'] for v in spec['variables'])):
            yield dict(zip(names,values))
    else:
        # Replay the exact adaptive generation using committed evaluations.
        config = spec['generation']
        center = config['initial']
        yield center
        if not rows:
            return
        incumbent = rows[0]
        cursor = 1
        visited = {_identity(center)}
        step = config['step_fraction']
        while step >= config['minimum_step_fraction']:
            winner = incumbent
            for variable in spec['variables']:
                name = variable['id']
                low,high = variable['bounds']
                for direction in (-1,1):
                    value = min(high,max(low,center[name]+direction*step*(high-low)))
                    trial = {**center,name:float(value)}
                    key = _identity(trial)
                    if key in visited:
                        continue
                    visited.add(key)
                    yield trial
                    if cursor >= len(rows):
                        return
                    row = rows[cursor]
                    cursor += 1
                    if _rank(spec,row) < _rank(spec,winner):
                        winner = row
            if winner is incumbent:
                step /= 2
            else:
                incumbent = winner
                center = winner['parameters']


def _atomic_json(path, record):
    temporary = path.with_suffix('.tmp')
    temporary.write_bytes(_encoded(record))
    temporary.replace(path)


def run_study(spec, directory, evaluate, *, registry=None, cancelled=None):
    """Run/resume a deterministic study.

    evaluate(parameters, context) returns a status, metrics, convergence,
    artifact_bytes and arbitrary JSON provenance. It receives candidate ID,
    remaining timeout/artifact budgets and cancellation predicate. The
    evaluator must enforce its subprocess and artifact limits.
    """
    import fcntl

    registry = registry or standard_registry()
    spec = validate_study(spec,registry)
    directory = Path(directory)
    directory.mkdir(parents=True,exist_ok=True)
    with (directory/'study.lock').open('a+b') as lock:
        try:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ContractError('Study is currently running.') from error
        return _run_locked(spec,directory,evaluate,registry,cancelled)


def _run_locked(spec,directory,evaluate,registry,cancelled):
    spec_path = directory/'study.json'
    identity = _identity(spec)
    if spec_path.exists():
        if _identity(json.loads(spec_path.read_bytes())) != identity:
            raise ContractError('Resume requires the identical study specification.')
    else:
        _atomic_json(spec_path,spec)
    journal = directory/'candidates'
    journal.mkdir(exist_ok=True)
    rows = []
    previous = identity
    for index,path in enumerate(sorted(journal.glob('*.json'))):
        if path.name != f'{index:06d}.json':
            raise ContractError('Study journal indices are not contiguous.')
        row = json.loads(path.read_bytes())
        recorded = row.pop('record_sha256',None)
        if row.get('previous_sha256') != previous or _identity(row) != recorded:
            raise ContractError('Study journal record identity differs.')
        previous = recorded
        row['record_sha256'] = recorded
        rows.append(row)
    status_path = directory/'status.json'
    if status_path.exists():
        status = json.loads(status_path.read_bytes())
        count = status.get('candidate_count')
        if (type(count) is not int or not 0 <= count <= len(rows)
                or status.get('study_sha256') != identity
                or status.get('journal_sha256') != (rows[count-1]['record_sha256'] if count else identity)):
            raise ContractError('Study journal is inconsistent with its last committed status.')
    evaluated = [row for row in rows if row['status'] != 'cancelled']
    sequence = _sequence(spec,evaluated)
    pending = None
    for row in rows:
        if pending is None:
            pending = next(sequence,None)
        if pending != row['parameters']:
            raise ContractError('Study journal does not match deterministic candidate generation.')
        if row['status'] != 'cancelled':
            pending = None
    limits = spec['limits']
    elapsed = sum(r['elapsed_seconds'] for r in rows)
    retained = sum(r['artifact_bytes'] for r in rows)
    initial = monotonic()
    reason = 'sequence_exhausted'
    while True:
        if cancelled and cancelled():
            reason = 'cancelled'
            break
        remaining = limits['timeout_seconds']-elapsed-(monotonic()-initial)
        if remaining <= 0:
            reason = 'timeout'
            break
        if len(evaluated) >= limits['max_evaluations'] or len(rows) >= 10000:
            reason = 'evaluation_limit'
            break
        if retained >= limits['artifact_bytes']:
            reason = 'artifact_limit'
            break
        candidate = pending if pending is not None else next(sequence,None)
        pending = None
        if candidate is None:
            break
        start = monotonic()
        index = len(rows)
        context = {'index':index,'candidate_id':f'{index:06d}',
                   'timeout_seconds':remaining,'artifact_bytes':limits['artifact_bytes']-retained,
                   'cancelled': cancelled}
        receipt = {}
        try:
            receipt = object_record(evaluate(deepcopy(candidate),context),'Candidate receipt')
            status = receipt.get('status')
            if status not in ('completed','invalid','failed','unconverged','cancelled'):
                raise ContractError('Invalid candidate status.')
            byte_count = receipt.get('artifact_bytes',0)
            if type(byte_count) is not int or byte_count < 0:
                raise ContractError('Invalid retained artifact byte count.')
            if byte_count > context['artifact_bytes']:
                receipt = {**receipt,'status':'failed','reason':'artifact_budget_exceeded'}
            elif status == 'completed':
                if spec['accuracy']['require_convergence'] and receipt.get('convergence',{}).get('status') != 'converged':
                    receipt = {**receipt,'status':'unconverged','reason':'required convergence not established'}
                else:
                    receipt = {**receipt,**score(spec,receipt.get('metrics',{}),registry)}
            _encoded(receipt)
        except (ContractError, OSError, ValueError, RuntimeError) as error:
            receipt = {**receipt,'status':'invalid' if isinstance(error,ContractError) else 'failed',
                       'reason':str(error)}
            if type(receipt.get('artifact_bytes')) is not int or receipt['artifact_bytes'] < 0:
                receipt['artifact_bytes'] = 0
            try:
                _encoded(receipt)
            except (TypeError,ValueError):
                receipt = {'status':'invalid','reason':'Candidate receipt is not portable JSON',
                           'artifact_bytes':receipt['artifact_bytes']}
        row = {**receipt,'parameters':candidate,'index':index,'previous_sha256':previous,
               'elapsed_seconds':monotonic()-start,'artifact_bytes':receipt.get('artifact_bytes',0)}
        previous = _identity(row)
        row['record_sha256'] = previous
        _atomic_json(journal/f'{index:06d}.json',row)
        rows.append(row)
        retained += row['artifact_bytes']
        if row['status'] == 'cancelled':
            reason = 'cancelled'
            break
        evaluated.append(row)
        # Recreate from durable rows: adaptive generation observes each outcome.
        if spec['generation']['method'] == 'coordinate_search':
            sequence = _sequence(spec,evaluated)
            for _ in evaluated:
                next(sequence)
    feasible = [row for row in rows if row['status']=='completed' and row['feasible']]
    selected = min(feasible,key=lambda row:_rank(spec,row)) if feasible and spec['objectives'] else None
    result = {'schema':'mcpfreecad.fem.study_result.v1','study_sha256':identity,
              'reason':reason,'candidate_count':len(rows),'evaluation_count':len(evaluated),'artifact_bytes':retained,
              'selected':selected,'journal_sha256':previous}
    _atomic_json(directory/'status.json',result)
    return result
