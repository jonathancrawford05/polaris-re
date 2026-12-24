# Third-party notices

Polaris RE is MIT. This file covers the one dependency under the GPL.

## hgam

- **Package:** `hgam`, <https://pypi.org/project/hgam/>. `pyproject.toml` allows `>=0.3.0,<0.4` and
  `uv.lock` installs 0.3.0. Source: <https://github.com/jonathancrawford05/hgam>.
- **Licence:** GPL-2.0-or-later. It is a derivative of R's `mgcv` (© Simon N. Wood), so that is its
  licence unless the rights holders agree otherwise.
- **How Polaris RE uses it:** it is the optional extra `hgam`, and `polaris_re/gam/hgam_adapter.py` is
  the only module of the package that imports it. Polaris RE itself stays MIT. A default install
  (`uv sync`, or `uv sync --extra dashboard`) does not include `hgam`.
- **Where it is installed:** by `uv sync --all-extras` or `--extra hgam`, in CI, and in the Docker images
  (the `runtime` and `dev` stages).

**The Docker image contains GPL-2.0-or-later code. It is built for internal CI and local use only and is
not distributed. Before an image is pushed to a registry or given to anyone, follow ADR-268 §Licensing**
(`docs/DECISIONS.md`, "Licensing and distribution").
