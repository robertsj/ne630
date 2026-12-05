"""Export the NE 630 diffusion worksheet using the course's XeLaTeX class."""
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

import numpy as np

from sgr import REGIONS, three_group_diffusion_table


def _number(value):
    """Four significant digits, with scientific notation for small reaction rates."""
    return rf"\num{{{value:.4g}}}" if np.isfinite(value) else r"\textemdash"


def _case_fields(results, table):
    p = results["params"]
    outer_radius = p["P"] / np.sqrt(np.pi)
    interfaces = [0., p["r_i"], p["r_c"], p["r_f"], outer_radius]
    geometry, groups = [], []
    incomplete = False
    for i, region in enumerate(REGIONS):
        rows = table.loc[table.region == region].set_index("group").loc[[1, 2, 3]]
        dims = [interfaces[i], interfaces[i + 1], rows.volume_cm3.iloc[0]]
        geometry.append(" & ".join([region, *map(_number, dims)]) + r" \\")
        if i:
            groups.append(r"\addlinespace[3pt]")
        for g, row in rows.iterrows():
            transport = row.transport if np.isfinite(row.diffusion_cm) else np.nan
            values = [row.flux, transport, row.diffusion_cm, row.absorption, row.scatter,
                      row.fission, row["nu-fission"]]
            groups.append(" & ".join([region if g == 1 else "", str(g), *map(_number, values)]) + r" \\")
            incomplete |= row.flux > 0 and not np.isfinite(values).all()
        incomplete |= rows.flux.sum() == 0

    infinite = p["H"] is None
    boundary = "outer radius" if infinite else "outer radius and both axial ends"
    conditions = {
        "vacuum": r"impose vacuum, $\phi+2D_i\partial_n\phi=0$",
        "reflective": r"apply reflection, $\partial_n\phi=0$",
    }
    group_bounds = []
    flux = results["flux"]
    bounds = flux.loc[(flux.scheme == "Three groups") & (flux.region == REGIONS[0])].set_index("group")
    for g, name in enumerate(("Fast", "Intermediate", "Thermal"), 1):
        lo, hi = bounds.loc[g, ["E_low_eV", "E_high_eV"]]
        low = _number(lo / 1e6) if lo >= 1e5 else _number(lo)
        if lo < 1e5 <= hi:
            low += r"\,\mathrm{eV}"
        high = _number(hi / 1e6) + r"\,\mathrm{MeV}" if hi >= 1e5 else _number(hi) + r"\,\mathrm{eV}"
        group_bounds.append(rf"\textbf{{{g} {name}}} \({low}\)--\({high}\)")
    counts = results["sampling"]
    powered = "q_prime_kw_cm" in results
    run_note = (rf"OpenMC MGXS, {counts['histories']:,} histories/generation, "
                rf"{counts['inactive']:,} inactive and {counts['generations'] - counts['inactive']:,} active. "
                rf"$k_{{\rm eff}}={results['k']:.2uL}$ (1$\sigma$).")
    if powered:
        run_note += rf" Local fission power $q'={_number(results['q_prime_kw_cm'])}\,\mathrm{{kW/cm}}$."
    if incomplete:
        sampling_note = (r"\textbf{Incomplete sampling.} Increase histories before condensing a region "
                         r"with zero total flux or a missing positive-weight constant.")
    elif table.isna().any().any():
        sampling_note = r"A dash marks an unsampled constant. Omit zero-flux groups from the sums."
    else:
        relative_sd = table.transport_sd / table.transport
        row = table.loc[relative_sd.idxmax()]
        sampling_note = (rf"The largest MGXS relative standard error on $\Sigma_{{\rm tr}}$ is "
                         rf"{100 * relative_sd.max():.1f}\% ({row.region.lower()}, group {row.group}).")
    return {
        "Pitch": _number(p["P"]), "Enrichment": _number(100 * results["u235_fraction"]),
        "HeightNote": ("The cell is axially infinite. Volumes refer to a 1 cm slice." if infinite
                       else rf"The cell height is $H={_number(p['H'])}$ cm. Volumes span the full height."),
        "GroupBounds": r"\qquad ".join(group_bounds) + ".",
        "GeometryRows": "\n".join(geometry), "GroupRows": "\n".join(groups),
        "FluxUnit": r"n/(cm$^2$\,s)" if powered else r"n/(cm$^2$\,source neutron)",
        "RunNote": run_note, "SamplingNote": sampling_note,
        "AxialTerm": "" if infinite else r"-\partial_z(D_i\partial_z\phi)",
        "BoundaryNote": f"At the {boundary}, {conditions[p['outer_bc']]}.",
    }


def export_diffusion_handout(results, path="sgr_diffusion_handout.pdf"):
    """Write a one-page PDF from a completed calculate() result and return its path."""
    table = three_group_diffusion_table(results)
    fields = _case_fields(results, table)
    destination = Path(path).expanduser()
    here = Path(__file__).resolve().parent
    compiler = shutil.which("xelatex")
    if compiler is None:
        raise RuntimeError("Install XeLaTeX and the NE 630 handout TeX packages to export a PDF.")
    with TemporaryDirectory(dir=destination.parent) as folder:
        work = Path(folder)
        shutil.copyfile(here / "sgr_diffusion_handout.tex", work / "handout.tex")
        shutil.copyfile(here.parents[1] / "handouts" / "ne630handout.cls", work / "ne630handout.cls")
        macros = [rf"\newcommand{{\{name}}}{{{value}}}" for name, value in fields.items()]
        (work / "case_data.tex").write_text("\n".join(macros), encoding="utf-8")
        job = subprocess.run([compiler, "-no-shell-escape", "-interaction=nonstopmode",
                              "-halt-on-error", "handout.tex"], cwd=work,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             text=True, errors="replace")
        if job.returncode:
            raise RuntimeError("XeLaTeX could not build the handout.\n" + "\n".join(job.stdout.splitlines()[-14:]))
        (work / "handout.pdf").replace(destination)
    return destination
