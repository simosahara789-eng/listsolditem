# Reverb Sold Links Collector — Streamlit version

This project creates a Streamlit app that collects direct links to **sold** Reverb listings in this format:

- `https://reverb.com/item/...?...show_sold=true`

## Features

- Choose **100**, **500**, or **1000** items
- Set **minimum** and optional **maximum** price
- Optionally **exclude Brand New** items
- Download the collected links as a `.txt` file

## Files

- `app.py` — Streamlit app
- `requirements.txt` — Python dependencies
- `packages.txt` — Linux libraries needed by Chromium on Streamlit Cloud

## Deploy on Streamlit Community Cloud

1. Create a new GitHub repo.
2. Upload these files to the repo root:
   - `app.py`
   - `requirements.txt`
   - `packages.txt`
3. In your repo, add a file named `setup.sh` with this content:

```bash
#!/usr/bin/env bash
python -m playwright install chromium
```

4. Also add a file named `.streamlit/config.toml` with this content:

```toml
[server]
headless = true
enableCORS = false
enableXsrfProtection = false
```

5. Commit and push.
6. Go to **streamlit.app** and deploy the repo.
7. In **Advanced settings**, set the **Main file path** to `app.py`.

## Local run

```bash
pip install -r requirements.txt
python -m playwright install chromium
streamlit run app.py
```

## Notes

- Reverb supports viewing sold listings through its marketplace filters.
- This app uses a headless browser because sold marketplace pages may lazy-load links as you scroll.
- If Reverb changes page structure, selectors may need small updates.
