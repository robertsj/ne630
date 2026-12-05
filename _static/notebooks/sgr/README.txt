SGR lesson materials — December 5, 2026 (Lesson 38)

Extract sgr_materials.zip and keep its folders intact. Open
notebooks/sgr/sgr_driver.ipynb with an OpenMC-enabled Jupyter kernel.
Requires OpenMC >= 0.14 (Python package and executable), compatible continuous-energy
neutron and thermal-scattering data, NumPy, pandas, Matplotlib, ipywidgets,
and IPython. Set OPENMC_CROSS_SECTIONS for your data library.

The notebook imports sgr.py and sgr_handout.py from its own folder.
Export handout requires XeLaTeX and the supplied course class at
handouts/ne630handout.cls (two directories above the notebook folder).
The source bundle preserves that required layout. Power is normalized with
neutron-only kappa-fission tallies: recoverable fission energy is deposited
locally. Photon data are not required. Non-fission heating and photon energy
redistribution/escape are omitted.

The provided PDF and case_data.tex were generated with the module defaults
(1000 histories/generation, 25 total generations, 5 inactive; q'=1 kW/cm).
Regenerated with local kappa-fission normalization and the Windows course data.
They are a reproducible teaching example, not a converged production calculation.
To compile the TeX directly, put sgr_diffusion_handout.tex, case_data.tex, and
ne630handout.cls together and run:
xelatex -no-shell-escape -interaction=nonstopmode -halt-on-error sgr_diffusion_handout.tex
Run twice for cross references. The class uses installed TeX packages and falls
back to TeX Gyre fonts when Myriad Pro is unavailable. No fonts are redistributed.

Windows verification (December 5, 2026)
-------------------------------------
Tested with the NE 630 Windows installation (OpenMC 0.15.4.dev215) in
JupyterLab and Chrome: full widget controls, Run OpenMC, geometry/spectrum
plots, and all 12 regional-data rows. Default k_eff = 1.5698 +/- 0.0075.
Launch OpenMC JupyterLab and select "Python (OpenMC for NE 630)" if prompted
for a kernel. Run all cells; keep sgr.py and sgr_handout.py beside the notebook.

The default analysis_threads=4 is harmless on the serial Windows build:
OpenMC ignores the -s 4 request and runs serially. The warning is hidden by
output=False. Tests with 4, 1, and None gave identical numerical results.
Use analysis_threads=None if you want to omit the thread request entirely.
