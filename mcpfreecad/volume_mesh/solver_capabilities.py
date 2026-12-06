"""Capability providers for external FEM solver adapters."""

import os
from shutil import which


_providers = {}
_FEM_PREFERENCES = 'User parameter:BaseApp/Preferences/Mod/Fem/'


def register_external_solver(solver_id, probe):
    """Register a startup-time availability probe for an adapter."""
    if not isinstance(solver_id, str) or not solver_id or not callable(probe):
        raise ValueError("A solver ID and callable capability probe are required.")
    if solver_id in _providers:
        raise ValueError(f"FEM solver capability already registered: {solver_id}")
    _providers[solver_id] = probe


def external_solvers(app):
    return [dict(probe(app), id=solver_id) for solver_id, probe in _providers.items()]


def _freecad_preference_probe(group, executable, use_default, binary_key, formats, fields, execution=False):
    def probe(app):
        preferences = app.ParamGet(_FEM_PREFERENCES + group)
        binary = (executable if preferences.GetBool(use_default, True)
                  else preferences.GetString(binary_key, ''))
        detected = bool(binary and which(binary))
        families = fields()
        return {'detected': detected, 'mesh_formats': list(formats),
                'study_families': list(families),
                'typical_result_fields': {family: list(quantities) for family, quantities in families.items()},
                'mcp_execution_available': bool(execution and detected and os.name == 'posix' and which('python3'))}
    return probe


# Use the execution adapters' study descriptors without probing their executables.


def _adapter_fields(solver):
    from ..fem.calculix import CalculixAdapter
    from ..fem.elmer import ElmerAdapter
    adapter = {'calculix': CalculixAdapter, 'elmer': ElmerAdapter}[solver]
    fields = {study.id: tuple(port.id for port in study.outputs)
              for study in adapter(None).capabilities().studies}
    if solver == 'calculix':
        fields['thermal'] = fields['steady_thermal']
    return fields


register_external_solver('calculix', _freecad_preference_probe(
    'Ccx', 'ccx', 'UseStandardCcxLocation', 'ccxBinaryPath', ('calculix',),
    lambda: _adapter_fields('calculix'), True,
))
register_external_solver('elmer', _freecad_preference_probe(
    'Elmer', 'ElmerSolver', 'UseStandardElmerLocation', 'elmerBinaryPath', ('native',),
    lambda: _adapter_fields('elmer'), True,
))
