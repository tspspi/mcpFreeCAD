"""Physical quantity definitions and explicit conversions at solver boundaries."""

from dataclasses import dataclass
from math import isfinite
import re


class ContractError(ValueError):
    """An analysis, field or adapter violates the shared FEM contract."""


# SI base dimensions in the order length, mass, time, current,
# thermodynamic temperature, amount of substance, luminous intensity.
DIMENSIONLESS = (0, 0, 0, 0, 0, 0, 0)
LENGTH = (1, 0, 0, 0, 0, 0, 0)
FORCE = (1, 1, -2, 0, 0, 0, 0)
PRESSURE = (-1, 1, -2, 0, 0, 0, 0)
TEMPERATURE = (0, 0, 0, 0, 1, 0, 0)
CONDUCTIVITY = (1, 1, -3, 0, -1, 0, 0)
HEAT_FLUX = (0, 1, -3, 0, 0, 0, 0)
POWER_DENSITY = (-1, 1, -3, 0, 0, 0, 0)
DENSITY = (-3, 1, 0, 0, 0, 0, 0)
ELECTRIC_POTENTIAL = (2, 1, -3, -1, 0, 0, 0)
ELECTRIC_FIELD = (1, 1, -3, -1, 0, 0, 0)
ELECTRIC_DISPLACEMENT = (-2, 0, 1, 1, 0, 0, 0)
CHARGE_DENSITY = (-3, 0, 1, 1, 0, 0, 0)
ELECTRIC_CONDUCTIVITY = (-3, -1, 3, 2, 0, 0, 0)
CURRENT_DENSITY = (-2, 0, 0, 1, 0, 0, 0)
SPECIFIC_HEAT = (2, 0, -2, 0, -1, 0, 0)
VELOCITY = (1, 0, -1, 0, 0, 0, 0)
ACCELERATION = (1, 0, -2, 0, 0, 0, 0)
VISCOSITY = (-1, 1, -1, 0, 0, 0, 0)
RATE = (0, 0, -1, 0, 0, 0, 0)
CURRENT = (0, 0, 0, 1, 0, 0, 0)
MAGNETIC_FIELD_STRENGTH = (-1, 0, 0, 1, 0, 0, 0)
MAGNETIC_VECTOR_POTENTIAL = (1, 1, -2, -1, 0, 0, 0)
MAGNETIC_FLUX_DENSITY = (0, 1, -2, -1, 0, 0, 0)
DIFFUSIVITY = (2, 0, -1, 0, 0, 0, 0)
MASS_FLUX = (-2, 1, -1, 0, 0, 0, 0)
MASS_SOURCE = (-3, 1, -1, 0, 0, 0, 0)


def _dimension(value):
    if (not isinstance(value, tuple) or len(value) != 7
            or any(type(exponent) is not int for exponent in value)):
        raise ContractError('A dimension must contain seven integer SI base exponents.')


@dataclass(frozen=True)
class Unit:
    symbol: str
    dimension: tuple
    scale: float = 1.0
    offset: float = 0.0
    temperature_kind: str | None = None

    def __post_init__(self):
        _dimension(self.dimension)
        if (not isinstance(self.symbol, str) or not self.symbol
                or not isfinite(self.scale) or self.scale <= 0 or not isfinite(self.offset)):
            raise ContractError('A unit requires a symbol and a finite positive conversion scale.')
        if self.temperature_kind not in (None, 'absolute', 'difference'):
            raise ContractError('Unknown temperature conversion semantics.')
        if self.temperature_kind is not None and self.dimension != TEMPERATURE:
            raise ContractError('Temperature conversion semantics require a temperature dimension.')
        if self.offset and self.temperature_kind != 'absolute':
            raise ContractError('An affine offset is supported only for absolute temperature.')


@dataclass(frozen=True)
class Quantity:
    identifier: str
    dimension: tuple
    unit: str
    value_type: str
    components: tuple
    description: str
    semantics: str
    revision: int = 1
    temperature_kind: str | None = None

    def __post_init__(self):
        _dimension(self.dimension)
        if (not isinstance(self.identifier, str)
                or not re.fullmatch(r'[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+', self.identifier)
                or type(self.revision) is not int or self.revision < 1):
            raise ContractError('Use a namespaced quantity identifier and positive revision.')
        if self.value_type not in ('scalar', 'vector', 'tensor', 'complex_scalar',
                                   'complex_vector', 'complex_tensor'):
            raise ContractError('Unknown quantity value type.')
        if (not isinstance(self.components, tuple) or not self.components
                or any(not isinstance(name, str) or not name for name in self.components)
                or len(set(self.components)) != len(self.components)):
            raise ContractError('Quantity components must have distinct nonempty names.')
        if self.value_type.endswith('scalar') and len(self.components) != 1:
            raise ContractError('A scalar quantity must have exactly one component.')
        if not self.description or not self.semantics:
            raise ContractError('A quantity must describe its meaning and physical semantics.')


class QuantityRegistry:
    """Explicit registrations shared by adapters and standalone consumers."""

    def __init__(self):
        self.units = {}
        self.quantities = {}

    def register_unit(self, unit):
        if unit.symbol in self.units:
            raise ContractError(f'Unit {unit.symbol!r} is already registered.')
        self.units[unit.symbol] = unit

    def register_quantity(self, quantity):
        key = quantity.identifier, quantity.revision
        if key in self.quantities:
            raise ContractError(f'Quantity {key!r} is already registered.')
        unit = self.unit(quantity.unit)
        if (unit.dimension != quantity.dimension or unit.scale != 1 or unit.offset != 0
                or unit.temperature_kind != quantity.temperature_kind):
            raise ContractError('A quantity must declare a canonical SI unit with matching semantics.')
        self.quantities[key] = quantity

    def unit(self, symbol):
        try:
            return self.units[symbol]
        except (KeyError, TypeError) as error:
            raise ContractError(f'Unknown physical unit {symbol!r}.') from error

    def quantity(self, identifier, revision=1):
        try:
            return self.quantities[identifier, revision]
        except (KeyError, TypeError) as error:
            raise ContractError(f'Unknown quantity {identifier!r} revision {revision!r}.') from error

    def compatible_unit(self, quantity, symbol):
        unit = self.unit(symbol)
        if unit.dimension != quantity.dimension or unit.temperature_kind != quantity.temperature_kind:
            raise ContractError(f'Unit {symbol!r} is incompatible with {quantity.identifier!r}.')
        return unit

    def convert(self, value, source, target):
        source, target = self.unit(source), self.unit(target)
        if source.dimension != target.dimension or source.temperature_kind != target.temperature_kind:
            raise ContractError('Units have incompatible dimensions or temperature semantics.')
        try:
            valid = type(value) in (int, float) and isfinite(value)
        except OverflowError:
            valid = False
        if not valid:
            raise ContractError('A converted physical value must be finite and real.')
        result = (value * source.scale + source.offset - target.offset) / target.scale
        if not isfinite(result):
            raise ContractError('Physical unit conversion overflowed.')
        return result


def standard_registry():
    """Create an independent registry of standard physical quantities."""
    registry = QuantityRegistry()
    for unit in (
        Unit('1', DIMENSIONLESS), Unit('rad', DIMENSIONLESS),
        Unit('deg', DIMENSIONLESS, 0.017453292519943295),
        Unit('s', (0,0,1,0,0,0,0)), Unit('ms', (0,0,1,0,0,0,0), .001),
        Unit('Hz', (0,0,-1,0,0,0,0)), Unit('kHz', (0,0,-1,0,0,0,0), 1000),
        Unit('m', LENGTH), Unit('mm', LENGTH, .001),
        Unit('m3', (3,0,0,0,0,0,0)), Unit('mm3', (3,0,0,0,0,0,0), 1e-9),
        Unit('N', FORCE), Unit('Pa', PRESSURE), Unit('MPa', PRESSURE, 1e6),
        Unit('GPa', PRESSURE, 1e9), Unit('kg/m3', DENSITY),
        Unit('K', TEMPERATURE, temperature_kind='absolute'),
        Unit('degC', TEMPERATURE, offset=273.15, temperature_kind='absolute'),
        Unit('delta_K', TEMPERATURE, temperature_kind='difference'),
        Unit('delta_degC', TEMPERATURE, temperature_kind='difference'),
        Unit('W/(m*K)', CONDUCTIVITY), Unit('W/m2', HEAT_FLUX),
        Unit('W/m3', POWER_DENSITY), Unit('J/(kg*K)', SPECIFIC_HEAT), Unit('1/K', (0,0,0,0,-1,0,0)),
        Unit('m2/s', DIFFUSIVITY), Unit('kg/(m2*s)', MASS_FLUX), Unit('kg/(m3*s)', MASS_SOURCE),
        Unit('m/s', VELOCITY), Unit('m/s2', ACCELERATION), Unit('Pa*s', VISCOSITY), Unit('1/s', RATE),
        Unit('A', CURRENT), Unit('A/m', MAGNETIC_FIELD_STRENGTH), Unit('T', MAGNETIC_FLUX_DENSITY), Unit('T*m', MAGNETIC_VECTOR_POTENTIAL),
        Unit('V', ELECTRIC_POTENTIAL), Unit('kV', ELECTRIC_POTENTIAL, 1000),
        Unit('V/m', ELECTRIC_FIELD), Unit('V/mm', ELECTRIC_FIELD, 1000),
        Unit('C/m2', ELECTRIC_DISPLACEMENT), Unit('C/m3', CHARGE_DENSITY),
        Unit('S/m', ELECTRIC_CONDUCTIVITY), Unit('A/m2', CURRENT_DENSITY),
    ):
        registry.register_unit(unit)

    xyz = ('x', 'y', 'z')
    symmetric = ('xx', 'yy', 'zz', 'xy', 'xz', 'yz')
    for quantity in (
        Quantity('mechanics.mode_frequency', (0,0,-1,0,0,0,0), 'Hz', 'scalar', ('value',),
                 'Natural vibration frequency', 'intensive'),
        Quantity('mechanics.mode_shape', DIMENSIONLESS, '1', 'vector', xyz,
                 'Dimensionless normalized mode shape, arbitrary vibration amplitude', 'intensive'),
        Quantity('mechanics.body_acceleration',ACCELERATION,'m/s2','vector',xyz,
                 'Prescribed body acceleration per unit mass','intensive'),
        Quantity('mechanics.displacement', LENGTH, 'm', 'vector', xyz,
                 'Displacement relative to the reference configuration', 'intensive'),
        Quantity('mechanics.force', FORCE, 'N', 'vector', xyz,
                 'Total applied force on a selected domain', 'extensive'),
        Quantity('mechanics.pressure', PRESSURE, 'Pa', 'scalar', ('value',),
                 'Applied compressive normal pressure', 'intensive'),
        Quantity('mechanics.young_modulus', PRESSURE, 'Pa', 'scalar', ('value',),
                 'Isotropic Young modulus', 'intensive'),
        Quantity('mechanics.poisson_ratio', DIMENSIONLESS, '1', 'scalar', ('value',),
                 'Isotropic Poisson ratio', 'intensive'),
        Quantity('mechanics.stress', PRESSURE, 'Pa', 'tensor', symmetric,
                 'Symmetric Cauchy stress tensor, tension positive', 'intensive'),
        Quantity('mechanics.strain', DIMENSIONLESS, '1', 'tensor', symmetric,
                 'Symmetric infinitesimal strain tensor with tensor shear components', 'intensive'),
        Quantity('mechanics.von_mises_stress', PRESSURE, 'Pa', 'scalar', ('value',),
                 'Von Mises equivalent stress', 'intensive'),
        Quantity('material.density', DENSITY, 'kg/m3', 'scalar', ('value',),
                 'Mass per unit volume', 'density'),
        Quantity('thermal.temperature', TEMPERATURE, 'K', 'scalar', ('value',),
                 'Absolute thermodynamic temperature', 'intensive', temperature_kind='absolute'),
        Quantity('thermal.temperature_difference', TEMPERATURE, 'delta_K', 'scalar', ('value',),
                 'Temperature difference', 'intensive', temperature_kind='difference'),
        Quantity('thermal.expansion_coefficient',(0,0,0,0,-1,0,0),'1/K','scalar',('value',),
                 'Isotropic linear thermal expansion coefficient','intensive'),
        Quantity('thermal.specific_heat', SPECIFIC_HEAT, 'J/(kg*K)', 'scalar', ('value',),
                 'Specific heat capacity per mass', 'intensive'),
        Quantity('thermal.conductivity', CONDUCTIVITY, 'W/(m*K)', 'scalar', ('value',),
                 'Isotropic thermal conductivity', 'intensive'),
        Quantity('thermal.heat_flux', HEAT_FLUX, 'W/m2', 'vector', xyz,
                 'Heat flow per unit area', 'density'),
        Quantity('thermal.normal_heat_flux', HEAT_FLUX, 'W/m2', 'scalar', ('value',),
                 'Prescribed heat flow per area, positive into the domain', 'density'),
        Quantity('thermal.power_density', POWER_DENSITY, 'W/m3', 'scalar', ('value',),
                 'Volumetric rate of heat generation', 'density'),
        Quantity('electromagnetics.potential', ELECTRIC_POTENTIAL, 'V', 'scalar', ('value',),
                 'Electrostatic scalar potential', 'intensive'),
        Quantity('electromagnetics.tangential_electric_field',ELECTRIC_FIELD,'V/m','scalar',('value',),
                 'Tangential electric field magnitude on a perfect conductor','intensive'),
        Quantity('electromagnetics.mode_frequency',RATE,'Hz','scalar',('value',),'Electromagnetic modal frequency','intensive'),
        Quantity('electromagnetics.electric_mode_shape',DIMENSIONLESS,'1','vector',xyz,
                 'Normalized projected electric eigenmode, arbitrary amplitude','intensive'),
        Quantity('electromagnetics.electric_field', ELECTRIC_FIELD, 'V/m', 'vector', xyz,
                 'Electric field in document coordinates', 'intensive'),
        Quantity('electromagnetics.relative_permittivity', DIMENSIONLESS, '1', 'scalar', ('value',),
                 'Isotropic relative permittivity', 'intensive'),
        Quantity('electromagnetics.magnetic_potential', CURRENT, 'A', 'scalar', ('value',),
                 'Magnetic scalar potential in current-free simply connected domain', 'intensive'),
        Quantity('electromagnetics.relative_permeability', DIMENSIONLESS, '1','scalar',('value',),
                 'Isotropic relative magnetic permeability','intensive'),
        Quantity('electromagnetics.magnetic_field_strength', MAGNETIC_FIELD_STRENGTH, 'A/m', 'vector',xyz,
                 'Magnetic field strength','intensive'),
        Quantity('electromagnetics.tangential_magnetic_vector_potential',MAGNETIC_VECTOR_POTENTIAL,'T*m','scalar',('value',),
                 'Homogeneous tangential magnetic vector potential boundary','intensive'),
        Quantity('electromagnetics.magnetic_flux_density',MAGNETIC_FLUX_DENSITY,'T','vector',xyz,
                 'Magnetic flux density','intensive'),
        Quantity('electromagnetics.electric_displacement', ELECTRIC_DISPLACEMENT, 'C/m2', 'vector', xyz,
                 'Electric displacement field', 'density'),
        Quantity('electromagnetics.charge_density', CHARGE_DENSITY, 'C/m3', 'scalar', ('value',),
                 'Free electric charge per volume', 'density'),
        Quantity('electromagnetics.conductivity', ELECTRIC_CONDUCTIVITY, 'S/m', 'scalar', ('value',),
                 'Isotropic electrical conductivity', 'intensive'),
        Quantity('electromagnetics.current_density', CURRENT_DENSITY, 'A/m2', 'vector', xyz,
                 'Electric current density', 'density'),
        Quantity('fluid.velocity', VELOCITY, 'm/s', 'vector', xyz,'Fluid velocity','intensive'),
        Quantity('fluid.pressure', PRESSURE, 'Pa', 'scalar', ('value',),'Fluid gauge pressure','intensive'),
        Quantity('fluid.dynamic_viscosity', VISCOSITY, 'Pa*s', 'scalar', ('value',),'Newtonian dynamic viscosity','intensive'),
        Quantity('fluid.body_acceleration', ACCELERATION,'m/s2','vector',xyz,'Body force per unit fluid mass','intensive'),
        Quantity('fluid.vorticity',RATE,'1/s','vector',xyz,'Curl of fluid velocity','intensive'),
        Quantity('fluid.velocity_divergence',RATE,'1/s','scalar',('value',),'Velocity divergence','intensive'),
        Quantity('transport.mass_concentration',DENSITY,'kg/m3','scalar',('value',),'Absolute mass concentration','density'),
        Quantity('transport.diffusivity',DIFFUSIVITY,'m2/s','scalar',('value',),'Isotropic mass diffusivity','intensive'),
        Quantity('transport.mass_flux',MASS_FLUX,'kg/(m2*s)','vector',xyz,'Total advective and diffusive mass flux','density'),
        Quantity('transport.diffusive_flux',MASS_FLUX,'kg/(m2*s)','vector',xyz,'Fickian diffusive mass flux','density'),
        Quantity('transport.normal_mass_flux',MASS_FLUX,'kg/(m2*s)','scalar',('value',),'Prescribed inward diffusive mass flux','density'),
        Quantity('transport.mass_source',MASS_SOURCE,'kg/(m3*s)','scalar',('value',),'Volumetric mass source','density'),
        Quantity('acoustics.sound_speed',VELOCITY,'m/s','scalar',('value',),'Small-signal sound speed','intensive'),
        Quantity('acoustics.pressure',PRESSURE,'Pa','scalar',('value',),'Acoustic pressure perturbation','intensive'),
        Quantity('acoustics.mode_frequency',RATE,'Hz','scalar',('value',),'Acoustic natural frequency','intensive'),
        Quantity('acoustics.mode_shape',DIMENSIONLESS,'1','scalar',('value',),'Normalized acoustic pressure mode, arbitrary amplitude','intensive'),
    ):
        registry.register_quantity(quantity)
    return registry
