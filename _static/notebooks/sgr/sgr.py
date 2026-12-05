"""One graphite/Na/TRISO-Zr macro element; OpenMC >= 0.14.

Edit the inputs below, then run: python sgr.py
Requires the OpenMC executable and a compatible continuous-energy data library.
Set cross_sections below or the OPENMC_CROSS_SECTIONS environment variable.

The fuel is the handout's all-carbon-coating surrogate (SiC replaced by C).
The two Na regions are static neutronics materials; fluid motion is not solved.
API reference: https://docs.openmc.org/en/stable/pythonapi/model.html
"""

from math import pi
from numbers import Integral
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd
import openmc
import openmc.mgxs as mgxs

# ----------------------------- EDIT INPUTS ---------------------------------
P = 20.0                         # cm: square block width in x and y
r_i, r_c, r_f = 0.3, 0.5, 3.5    # cm: irradiation zone, coolant, fuel outer radii
H = None                        # cm: height; None means axially infinite
f = 0.05                         # U235/(U235+U238), ATOM fraction; 0.05 = 5 at%
triso_vf = 0.60                  # coated-particle volume fraction within fuel
T_inner, T_coolant = 600.0, 600.0 # K
T_fuel, T_graphite = 900.0, 600.0 # K
rho_inner, rho_coolant = 0.85, 0.85  # g/cm3: assigned liquid-Na densities
rho_graphite = 1.70              # g/cm3
graphite_sab = "c_Graphite"       # must exist in the selected data library
fuel_carbon_sab = "c_Graphite"    # graphite S(a,b) approximation for coating C
particles, batches, inactive = 1000, 25, 5
seed, threads = 17, None
outer_bc = "reflective"              # all exterior faces; internal surfaces transmit
cross_sections = None            # e.g. r"C:\nuclear_data\cross_sections.xml"
workdir = Path("sgr_run")
run_transport, make_plot = True, True

# From the axis outward: Na-filled irradiation zone, Na coolant, fuel, graphite.
# Cladding is omitted.
# Temperatures and densities are independent inputs; no expansion law is used.
# Set either *_sab input to None to omit that thermal-scattering treatment.


REGIONS = ("Irradiation zone", "Coolant", "Fuel", "Graphite")
EDGES = np.array([1e-5, 1., 1e5, 1e7])  # eV, ascending in tally arrays
SCHEMES = {"Three groups": EDGES, "Two groups · 1 eV": EDGES[[0, 1, 3]],
           "Two groups · 0.1 MeV": EDGES[[0, 2, 3]]}
FINE = np.concatenate([np.geomspace(lo, hi, 21)[:-1] for lo, hi in zip(EDGES, EDGES[1:])] + [EDGES[-1:]])
SCORES = ["total", "scatter", "absorption", "(n,gamma)", "fission", "nu-fission"]
CASMO_EDGES = mgxs.GROUP_STRUCTURES["CASMO-70"]
# Higher statistics for region and nuclide tallies than for the quick CLI run.
analysis_particles, analysis_batches, analysis_inactive = particles, batches, inactive
analysis_threads = 4


def default_geometry():
    return dict(r_i=r_i, r_c=r_c, r_f=r_f, P=P, H=H, outer_bc=outer_bc)


def check_geometry(r_i, r_c, r_f, P, H, outer_bc):
    if not (np.isfinite(P) and 0 < r_i < r_c < r_f < P/2):
        raise ValueError("Choose dimensions with 0 < r_i < r_c < r_f < P/2.")
    if H is not None and not (np.isfinite(H) and H > 0):
        raise ValueError("Choose a positive finite H or select infinite height.")


def radial_grid(r_i, r_c, r_f, P):
    limits = [0, r_i, r_c, r_f, P / np.sqrt(2)]
    return np.r_[0., np.concatenate([np.linspace(a, b, 5)[1:] for a, b in zip(limits, limits[1:])])]


def enclosed_area(radii, P):
    # Disk intersected with the square: subtract four circular segments beyond the flats.
    area = pi * radii**2
    a = P/2
    outside = radii > a
    r = radii[outside]
    area[outside] -= 4 * (r**2 * np.arccos(a/r) - a * np.sqrt(r**2 - a**2))
    return area


def build_model(*, u235_fraction=None, **geometry):
    """Build the original four-cell model with optional geometry and fuel overrides."""
    return _build_model(f=f if u235_fraction is None else u235_fraction, **(default_geometry() | geometry))


def _build_model(r_i, r_c, r_f, P, H, outer_bc, f):
    check_geometry(r_i, r_c, r_f, P, H, outer_bc)
    if not (0.0 <= f <= 1.0 and 0.0 < triso_vf <= 1.0):
        raise ValueError("Require 0 <= f <= 1 and 0 < triso_vf <= 1.")

    def single_nuclide(name, nuclide, rho, temperature):
        material = openmc.Material(name=name, temperature=temperature)
        material.add_nuclide(nuclide, 1.0, "ao")
        material.set_density("g/cm3", rho)
        return material

    inner = single_nuclide("Irradiation zone sodium", "Na23", rho_inner, T_inner)
    coolant = single_nuclide("Flowing liquid sodium", "Na23", rho_coolant, T_coolant)
    graphite = single_nuclide("Graphite block", "C12", rho_graphite, T_graphite)
    if graphite_sab:
        graphite.add_s_alpha_beta(graphite_sab)

    fuel = openmc.Material(name="Homogenized TRISO + Zr90", temperature=T_fuel)
    # Absolute atom densities (atom/b-cm) at 60% coated particles / 40% Zr.
    # Optional VF changes scale particle constituents and matrix separately.
    s = triso_vf / 0.60
    N_U = 2.1833508359765602e-3 * s  # fixed versus enrichment f
    densities = {"U235": f * N_U, "U238": (1.0 - f) * N_U,
                 "O16": 2.0 * N_U, "C12": 4.0974993662276256e-2 * s,
                 "Zr90": 1.7469324188695873e-2 * (1.0 - triso_vf) / 0.40}
    for nuclide, density in densities.items():
        if density > 0.0:
            fuel.add_nuclide(nuclide, density, "ao")
    fuel.set_density("sum")  # sum absolute atom densities; do not renormalize to g/cm3
    if fuel_carbon_sab:
        fuel.add_s_alpha_beta(fuel_carbon_sab)
    materials = openmc.Materials([inner, coolant, fuel, graphite])
    if cross_sections:
        materials.cross_sections = str(Path(cross_sections).expanduser().resolve())

    # An infinite square prism, optionally capped by vacuum z planes.
    box = openmc.model.RectangularPrism(P, P, axis="z", boundary_type=outer_bc)
    domain = -box
    if H is not None:
        bottom = openmc.ZPlane(z0=-H / 2.0, boundary_type=outer_bc)
        top = openmc.ZPlane(z0=H / 2.0, boundary_type=outer_bc)
        domain = domain & +bottom & -top
    si, sc, sf = (openmc.ZCylinder(r=r) for r in (r_i, r_c, r_f))
    cells = [openmc.Cell(name="Irradiation zone", fill=inner, region=-si & domain),
             openmc.Cell(name="Coolant annulus", fill=coolant, region=+si & -sc & domain),
             openmc.Cell(name="Fuel annulus", fill=fuel, region=+sc & -sf & domain),
             openmc.Cell(name="Graphite", fill=graphite, region=+sf & domain)]
    geometry = openmc.Geometry(cells)

    settings = openmc.Settings()
    settings.run_mode = "eigenvalue"
    settings.particles, settings.batches, settings.inactive = particles, batches, inactive
    settings.seed = seed
    settings.temperature = {"method": "interpolation"}
    z = (openmc.stats.Uniform(-H / 2.0, H / 2.0) if H is not None
         else openmc.stats.Discrete([0.0], [1.0]))
    settings.source = openmc.IndependentSource(
        space=openmc.stats.CylindricalIndependent(
            r=openmc.stats.PowerLaw(r_c, r_f, 1.0),  # p(r) proportional to r
            phi=openmc.stats.Uniform(0.0, 2.0 * pi), z=z),
        angle=openmc.stats.Isotropic(), energy=openmc.stats.Watt())
    settings.statepoint = {"batches": [batches]}

    plot = openmc.Plot()
    plot.filename, plot.basis, plot.origin = "macro_element_xy", "xy", (0.0, 0.0, 0.0)
    plot.width, plot.pixels, plot.color_by = (P, P), (800, 800), "material"
    plot.colors = {inner: "gold", coolant: "orange", fuel: (81, 40, 136),
                   graphite: "lightgray"}
    return openmc.model.Model(geometry=geometry, materials=materials,
                              settings=settings, plots=openmc.Plots([plot]))


def make_tallies(model, shells, *, score_power=False):
    """Build flux, optional local fission-energy tallies, and material-domain MGXS libraries."""
    tallies = openmc.Tallies()
    mats = model.materials
    neutron = [openmc.ParticleFilter(["neutron"])] if model.settings.photon_transport else []

    def add_flux(name, domain, edges):
        tally = openmc.Tally(name=name)
        tally.filters = [*neutron, domain, openmc.EnergyFilter(edges)]
        tally.scores, tally.nuclides, tally.estimator = ["flux"], ["total"], "tracklength"
        tallies.append(tally)

    spatial = openmc.MaterialFilter(mats)
    add_flux("CASMO-70 flux", spatial, CASMO_EDGES)
    add_flux("radial spectra", openmc.CellFilter(shells), FINE)
    for scheme, edges in SCHEMES.items():
        add_flux(scheme, spatial, edges)

    libraries = {}
    for scheme, edges, reactions in (
        ("Three groups", EDGES, [*SCORES, "scatter matrix", "chi", "transport"]),
        ("CASMO-70", CASMO_EDGES, SCORES),
    ):
        library = mgxs.Library(model.geometry, by_nuclide=True, mgxs_types=reactions)
        library.domain_type = "material"
        library.domains = list(mats)
        library.energy_groups = mgxs.EnergyGroups(edges)
        library.correction = None  # Physical P0 transfer without a transport correction.
        library.build_library()
        for mat in mats:
            for reaction in reactions:
                xs = library.get_mgxs(mat, reaction)
                if reaction == "scatter matrix":
                    # Weight the analog transfer rates by the same track-length flux as the scalar XS.
                    xs.tallies["flux"].estimator = "tracklength"
                for tally in xs.tallies.values():
                    tally.filters = [*neutron, *tally.filters]
                    tallies.append(tally, merge=True)
        libraries[scheme] = library

    if score_power:
        # Recoverable fission energy, deposited at the fission site. No photon data needed.
        # Keep the deposition tally names/results keys for notebook compatibility.
        for name, filters in (("regional deposition", [spatial]), ("total deposition", [])):
            tally = openmc.Tally(name=name)
            tally.filters, tally.scores = [*neutron, *filters], ["kappa-fission"]
            tallies.append(tally)
    # Share equal filters so the XML exporter can keep their original IDs.
    filters_by_value = {}
    for tally in tallies:
        tally.filters = [filters_by_value.setdefault(filt, filt) for filt in tally.filters]
    return tallies, libraries


def mgxs_tables(libraries):
    """Format MGXS in fast-to-thermal order, retaining undefined bins in the tables."""
    xs_frames, matrices, spectra = [], [], []
    for scheme, library in libraries.items():
        groups = np.arange(1, library.num_groups + 1)
        for region, mat in zip(REGIONS, library.domains):
            reactions = {score: library.get_mgxs(mat, score) for score in SCORES}
            total_xs = reactions["total"]
            sampled = total_xs.get_flux() > 0
            densities = dict(zip(total_xs.get_nuclides(), total_xs.get_nuclide_densities()))
            for nuclide, density in [*densities.items(), ("Region total", sum(densities.values()))]:
                total = nuclide == "Region total"
                selection = "sum" if total else [nuclide]
                key = dict(scheme=scheme, region=region, group=groups, nuclide=nuclide)
                formats = [("macro", "cm⁻¹")] if total else [("macro", "cm⁻¹"), ("micro", "b")]
                for xs_type, units in formats:
                    values = {score: xs.get_xs(nuclides=selection, xs_type=xs_type)
                              for score, xs in reactions.items()}
                    frame = pd.DataFrame(dict(**key, N_atom_bcm=density, units=units, **values))
                    frame.loc[~sampled, SCORES] = np.nan
                    xs_frames.append(frame)

                if "scatter matrix" in library.mgxs_types:
                    transfer = library.get_mgxs(mat, "scatter matrix")
                    macro = transfer.get_xs(nuclides=selection, xs_type="macro")
                    matrix = pd.DataFrame(dict(
                        scheme=scheme, region=region, group=np.repeat(groups, len(groups)),
                        nuclide=nuclide, outgoing=np.tile(groups, len(groups)),
                        macro_cm_inv=macro.ravel(), micro_b=np.nan))
                    if not total:
                        matrix["micro_b"] = transfer.get_xs(nuclides=selection, xs_type="micro").ravel()
                    matrix.loc[~np.repeat(sampled, len(groups)), ["macro_cm_inv", "micro_b"]] = np.nan
                    matrices.append(matrix)

                    chi = library.get_mgxs(mat, "chi").get_xs(nuclides=selection)
                    # Report birth fractions conditional on emission in the tabulated energy window.
                    in_window = chi.sum()
                    spectra.append(pd.DataFrame(dict(**key, chi=chi / in_window if in_window else np.nan)))
    return tuple(pd.concat(frames, ignore_index=True) for frames in (xs_frames, matrices, spectra))


def carbon_absorption_fraction(library):
    # Each MGXS reaction rate is already integrated over its material volume.
    carbon = total = 0.
    for mat in library.domains:
        rates = library.get_mgxs(mat, "absorption").rxn_rate_tally
        total += rates.mean.sum()
        if "C12" in rates.nuclides:
            carbon += rates.get_values(nuclides=["C12"]).sum()
    return carbon / total if total else np.nan


def read_results(sp, libraries, radii, P, H):
    volumes = np.diff(enclosed_area(radii, P)) * (H or 1.)
    region_volumes = volumes.reshape(4, 4).sum(axis=1)
    for library in libraries.values():
        library.load_from_statepoint(sp)
    three_group = libraries["Three groups"]
    material_ids = tuple(mat.id for mat in three_group.domains)

    def regional_flux(tally, value="mean"):
        # MGXS tally merging can sort material bins by ID instead of radial order.
        values = tally.get_values(scores=["flux"], filters=[openmc.MaterialFilter],
                                  filter_bins=[material_ids], value=value)
        return values.reshape(len(material_ids), -1)

    fine = sp.get_tally(name="radial spectra").mean.reshape(len(volumes), len(FINE)-1)
    casmo = sp.get_tally(name="CASMO-70 flux")
    casmo_flux = regional_flux(casmo) / region_volumes[:, None]
    radial_flux = {}
    for scheme, edges in SCHEMES.items():
        indices = np.searchsorted(FINE, edges)
        # Sum track lengths over energy, then divide only by radial-bin volume.
        radial_flux[scheme] = np.column_stack([
            fine[:, lo:hi].sum(axis=1) for lo, hi in zip(indices, indices[1:])
        ]) / volumes[:, None]
    flux_rows = []
    group_libraries = {}

    for scheme, edges in (SCHEMES | {"CASMO-70": CASMO_EDGES}).items():
        if scheme in libraries:
            group_libraries[scheme] = libraries[scheme]
        else:
            group_libraries[scheme] = three_group.get_condensed_library(mgxs.EnergyGroups(edges))
        tally = casmo if scheme == "CASMO-70" else sp.get_tally(name=scheme)
        phi = regional_flux(tally)
        sigma = regional_flux(tally, value="std_dev")
        for m, region in enumerate(REGIONS):
            for j in reversed(range(len(edges) - 1)):
                path = phi[m, j]
                key = dict(scheme=scheme, region=region, group=len(edges)-1-j)
                flux_rows.append(dict(**key, E_low_eV=edges[j], E_high_eV=edges[j+1],
                                      flux=path/region_volumes[m], flux_sd=sigma[m,j]/region_volumes[m],
                                      rel_err=sigma[m,j]/path if path else np.nan))
    flux = pd.DataFrame(flux_rows)
    xs, scatter, chi = mgxs_tables(group_libraries)
    carbon_share = {"coarse": carbon_absorption_fraction(three_group),
                    "CASMO-70": carbon_absorption_fraction(libraries["CASMO-70"])}
    return dict(k=sp.keff, radii=radii, volumes=volumes, radial_flux=radial_flux,
                radial_phi_E=fine / (volumes[:, None] * np.diff(FINE)),
                casmo_flux=casmo_flux, casmo_phi_E=casmo_flux / np.diff(CASMO_EDGES),
                flux=flux, xs=xs, carbon_absorption_fraction=carbon_share,
                scatter=scatter, chi=chi, mgxs=three_group)


def three_group_region_table(results):
    """Regional macroscopic XS (cm⁻¹), volume (cm³), and volume-averaged group flux.

    Flux follows the normalization of results. For assembly homogenization,
    weight each cross section by the product of its row's flux and volume.
    Scatter is the incident-group scattering cross section over all outgoing energies.
    """
    xs = results["xs"]
    macro = xs.loc[(xs.scheme == "Three groups") & (xs.nuclide == "Region total")
                   & (xs.units == "cm⁻¹"),
                   ["region", "group", "absorption", "fission", "scatter", "nu-fission"]]
    flux = results["flux"]
    table = flux.loc[flux.scheme == "Three groups", ["region", "group", "flux"]].merge(
        macro, on=["region", "group"], validate="one_to_one")
    volumes = results["volumes"].reshape(len(REGIONS), -1).sum(axis=1)
    table.insert(2, "volume_cm3", table.region.map(dict(zip(REGIONS, volumes))))
    return table


def three_group_diffusion_table(results):
    """Regional data with macroscopic transport XS (cm⁻¹) and P1 diffusion coefficients (cm)."""
    library = results.get("mgxs")
    if library is None or "transport" not in library.mgxs_types:
        raise ValueError("Run OpenMC again to score the three-group transport correction.")

    frames = []
    for region, mat in zip(REGIONS, library.domains):
        xs = library.get_mgxs(mat, "transport")
        transport = xs.get_xs(nuclides="sum", xs_type="macro")
        transport_sd = xs.get_xs(nuclides="sum", xs_type="macro", value="std_dev")
        # TransportXS uses track length for the total and analog flux for the P1 correction.
        # Tally bins run low to high in energy; get_xs returns group 1 (fast) first.
        analog_flux = xs.tallies["flux (analog)"].mean.ravel()[::-1]
        sampled = (xs.get_flux() > 0) & (analog_flux > 0)
        transport = np.where(sampled, transport, np.nan)
        diffusion = np.full_like(transport, np.nan)
        np.divide(1., 3. * transport, out=diffusion, where=transport > 0)
        frames.append(pd.DataFrame(dict(region=region, group=np.arange(1, library.num_groups + 1),
                                        transport=transport, transport_sd=np.where(sampled, transport_sd, np.nan),
                                        diffusion_cm=diffusion)))
    return three_group_region_table(results).merge(pd.concat(frames), on=["region", "group"],
                                                   validate="one_to_one")


def carbon_comparison(results, scheme):
    """Compare spectrum-averaged microscopic C-12 data against graphite in the same group."""
    xs = results["xs"]
    carbon = xs.loc[(xs.scheme == scheme) & (xs.nuclide == "C12") & (xs.units == "b"),
                    ["region", "group", "total", "scatter", "absorption"]].copy()
    graphite = carbon.loc[carbon.region == "Graphite"].set_index("group")
    for reaction in ("scatter", "absorption"):
        reference = carbon.group.map(graphite[reaction]).replace(0, np.nan)
        carbon[f"{reaction}_difference_pct"] = 100 * (carbon[reaction] / reference - 1)
    carbon["absorption_pct_total"] = 100 * carbon.absorption / carbon.total.replace(0, np.nan)
    flux = results["flux"]
    return carbon.merge(flux.loc[flux.scheme == scheme, ["group", "region", "rel_err"]],
                        on=["group", "region"]).sort_values(["group", "region"])


def default_sampling():
    return dict(histories=analysis_particles, generations=analysis_batches, inactive=analysis_inactive)


def check_sampling(histories, generations, inactive):
    if any(isinstance(x, bool) or not isinstance(x, Integral) for x in (histories, generations, inactive)):
        raise ValueError("Sampling counts must be integers.")
    if histories < 1 or inactive < 0:
        raise ValueError("Use positive histories per generation and nonnegative inactive generations.")
    if generations - inactive < 2:
        raise ValueError("Leave at least two active generations to estimate the reported uncertainties.")


def check_linear_power(q_prime_kw_cm):
    if not np.isfinite(q_prime_kw_cm) or q_prime_kw_cm <= 0:
        raise ValueError("Enter a finite positive q′ in kW/cm.")


def normalize_to_linear_power(results, q_prime_kw_cm):
    """Scale an eigenvalue flux shape to the element's height-averaged local fission power.

    The kappa-fission score treats recoverable fission energy as locally deposited;
    it excludes non-fission heating and photon redistribution or escape. The legacy
    deposition/heating keys contain this local fission-energy approximation.

    Results from a power-normalized calculation retain their original per-source
    tallies. Changing q_prime_kw_cm therefore requires no further transport. Flux
    standard errors are conditional on the estimated source rate.
    """
    check_linear_power(q_prime_kw_cm)
    raw = results.get("per_source", results)
    if "total_deposition_ev" not in raw:
        raise ValueError("Calculate with q_prime_kw_cm to score local kappa-fission energy.")
    energy = raw["total_deposition_ev"]
    if not np.isfinite(energy) or energy <= 0:
        raise ValueError("Total local fission energy per source must be finite and positive.")
    # Infinite-height fluxes were volume-normalized using a 1 cm reference slice.
    length = raw["params"]["H"] or 1.0
    power_w = 1000 * q_prime_kw_cm * length
    rate = power_w / (energy * openmc.data.JOULE_PER_EV)
    heating = raw["deposition"].copy()
    heating["power_W"] = heating["eV/source"] * openmc.data.JOULE_PER_EV * rate
    heating["kW/cm"] = heating["power_W"] / (1000 * length)
    heating["fraction"] = heating["eV/source"] / energy

    flux = raw["flux"].copy()
    flux[["flux", "flux_sd"]] *= rate
    return dict(raw, per_source=raw, q_prime_kw_cm=q_prime_kw_cm, source_rate_s=rate,
                power_W=power_w, heating=heating, flux=flux,
                radial_flux={name: values * rate for name, values in raw["radial_flux"].items()},
                radial_phi_E=raw["radial_phi_E"] * rate, casmo_flux=raw["casmo_flux"] * rate,
                casmo_phi_E=raw["casmo_phi_E"] * rate)


def calculate(params=None, *, sampling=None, u235_fraction=None, q_prime_kw_cm=None):
    """Score neutron data, optionally normalized to local kappa-fission power at q′ (kW/cm)."""
    score_power = q_prime_kw_cm is not None
    if score_power:
        check_linear_power(q_prime_kw_cm)
    geometry = default_geometry() | (params or {})
    counts = default_sampling() | (sampling or {})
    check_sampling(**counts)
    fraction = f if u235_fraction is None else u235_fraction
    model = build_model(**geometry, u235_fraction=fraction)
    radii = radial_grid(geometry["r_i"], geometry["r_c"], geometry["r_f"], geometry["P"])
    # Each new shell inherits its original cell's boundaries, including the square corners.
    shells = []
    cells_by_material = {cell.fill.id: cell for cell in model.geometry.get_all_cells().values()}
    for i, material in enumerate(model.materials):
        cell = cells_by_material[material.id]
        remainder = cell.region
        for j in range(4):
            region = remainder
            if j < 3:
                boundary = openmc.ZCylinder(r=radii[4*i + j + 1])
                region = remainder & -boundary
                remainder = cell.region & +boundary
            shells.append(openmc.Cell(name=f"{cell.name} {j + 1}", fill=material, region=region))
    model.geometry = openmc.Geometry(shells)
    model.settings.generations_per_batch = 1
    model.settings.particles = counts["histories"]
    model.settings.batches = counts["generations"]
    model.settings.inactive = counts["inactive"]
    model.settings.statepoint = {"batches": [counts["generations"]]}
    model.settings.photon_transport = False
    model.tallies, libraries = make_tallies(model, shells, score_power=score_power)
    with TemporaryDirectory(prefix="sgr-openmc-") as folder:
        statepoint = model.run(cwd=folder, threads=analysis_threads, output=False)
        with openmc.StatePoint(statepoint) as sp:
            data = read_results(sp, libraries, radii, geometry["P"], geometry["H"])
            if score_power:
                dep = sp.get_tally(name="regional deposition")
                total = sp.get_tally(name="total deposition")
                data["power_normalization"] = "kappa-fission"
                data["total_deposition_ev"] = total.mean.item()
                data["total_deposition_sd_ev"] = total.std_dev.item()
                data["deposition"] = pd.DataFrame({
                    "Region": REGIONS, "eV/source": dep.mean.ravel(),
                    "1σ (eV/source)": dep.std_dev.ravel(),
                })
    raw = dict(params=geometry, sampling=counts, u235_fraction=fraction, **data)
    return normalize_to_linear_power(raw, q_prime_kw_cm) if score_power else raw


if __name__ == "__main__":
    model = build_model()
    workdir.mkdir(parents=True, exist_ok=True)
    model.export_to_xml(directory=workdir)
    print(f"Radial order: irradiation zone (Na) -> coolant (Na) -> fuel -> graphite; f = {f:.6g} (atom fraction)")
    print(f"Axial extent: {'infinite (lateral leakage only)' if H is None else str(H) + ' cm'}")
    if make_plot:
        openmc.plot_geometry(cwd=workdir)
    if run_transport:
        statepoint = model.run(cwd=workdir, threads=threads, export_model_xml=False)
        with openmc.StatePoint(statepoint) as sp:
            print(f"\nk_eff = {sp.keff} (reported uncertainty is 1 sigma)")
