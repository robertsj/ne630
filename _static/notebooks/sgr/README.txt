SGR lesson materials — December 4, 2026 (Lesson 38)

Extract sgr_materials.zip and keep its folders intact. Open
notebooks/sgr/sgr_driver.ipynb with an OpenMC-enabled Jupyter kernel.
Requires OpenMC >= 0.14 (Python package and executable), compatible continuous-energy
neutron/photon and thermal-scattering data, NumPy, pandas, Matplotlib, ipywidgets,
and IPython. Set OPENMC_CROSS_SECTIONS for your data library.

The notebook imports sgr.py and sgr_handout.py from its own folder.
Export handout requires XeLaTeX and the supplied course class at
handouts/ne630handout.cls (two directories above the notebook folder).
The source bundle preserves that required layout; no model code was changed.

The provided PDF and case_data.tex were generated with the module defaults
(1000 histories/generation, 25 total generations, 5 inactive; q'=1 kW/cm).
They are a reproducible teaching example, not a converged production calculation.
To compile the TeX directly, put sgr_diffusion_handout.tex, case_data.tex, and
ne630handout.cls together and run:
xelatex -no-shell-escape -interaction=nonstopmode -halt-on-error sgr_diffusion_handout.tex
Run twice for cross references. The class uses installed TeX packages and falls
back to TeX Gyre fonts when Myriad Pro is unavailable. No fonts are redistributed.
