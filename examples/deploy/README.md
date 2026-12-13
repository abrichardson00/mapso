# Deploying a mapso notebook as an app

`Dockerfile` serves `examples/18_live_remote.py` (USGS's live earthquake feed, no local
data) with `marimo run`: the notebook as an app, its code hidden, one Python kernel per
visitor.

```bash
docker build -f examples/deploy/Dockerfile -t mapso-app .
docker run -p 7860:7860 mapso-app      # http://localhost:7860
```

## On Hugging Face Spaces

Create a Space with the **Docker** SDK, and give it this Dockerfile, the files it copies,
and a `README.md` starting with:

```yaml
---
title: mapso demo
sdk: docker
app_port: 7860
---
```

## Sizing

Each visitor gets their own kernel, so their own DuckDB and their own copy of every
source's build. Building is the expensive part: for a big dataset, build the tiles once
(`add_data(..., persist_parquet_files=True)` in the image, or `export_tiles`) and have
the app read them (`add_tiles`, or `add_data(..., parquet_url=...)` for tiles in cloud
storage). DuckDB's memory limit is 40% of the memory available when the map is created;
set `Map(memory_limit="2GB")` to match the container.
