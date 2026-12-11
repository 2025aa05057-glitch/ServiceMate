# ServiceMate — Jupyter (no Chrome UI)

This folder is **standalone**. It does not change `app.py`, `agent/`, or other project code.
The notebook imports the existing ServiceMate package from the parent directory.

## One-time setup

From the **project root** (`service-mate/`):

```bash
# use the project venv (already has jupyter if you installed it)
source venv/bin/activate

# if jupyter is missing:
#   uv pip install jupyter ipykernel --python ./venv/bin/python
#   python -m ipykernel install --user --name=servicemate --display-name="Python (ServiceMate)"

# API key for live Gemini turns (optional for offline cells)
# .env should already exist in the project root
```

## Run

```bash
cd /path/to/service-mate
source venv/bin/activate
jupyter notebook jupyter/ServiceMate_Demo.ipynb
# or: jupyter lab jupyter/ServiceMate_Demo.ipynb
```

Kernel: choose **Python (ServiceMate)** or the `venv` interpreter.

## What’s inside

| File | Purpose |
|------|---------|
| `ServiceMate_Demo.ipynb` | Full chat demo: bill, confirm, Hinglish, OOS, failure, memory |
| `README.md` | This file |

Offline mode (no API key) is a cell in the notebook (`nlu_method=rules`, `response_mode=template`).
