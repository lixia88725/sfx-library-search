# Build and search an offline CLAP2-S index

Run these commands from the repository root. The smoke library is synthesized locally; no recordings, index, credentials or model weights are distributed. Use only media you have permission to process. The one-time model download contacts Hugging Face; indexing and searching then run locally on CPU.

```sh
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
DEMO=$(mktemp -d "${TMPDIR:-/tmp}/clap-smoke.XXXXXXXX")
python scripts/make_smoke_assets.py "$DEMO/library"
cat > "$DEMO/config.json" <<'JSON'
{
  "library_root": "library",
  "index_path": "index/smoke.npz",
  "model_cache": "models",
  "state_dir": "state",
  "port": 8765
}
JSON
python scripts/search.py --config "$DEMO/config.json" fetch-model
python scripts/search.py --config "$DEMO/config.json" build
python scripts/search.py --config "$DEMO/config.json" search 'a bell ringing repeatedly' --limit 3
```

The config paths above are relative to the config file, not the working directory. Use absolute paths if sharing this configuration with an independently installed web service. `model_cache` is the Hugging Face Hub cache directory (contains `models--laion--…`); an existing HF home containing `hub/` is also accepted. To reuse cached weights, point to the cache and skip `fetch-model`. Both operations use revision `c36ea6e8f98edc0e2ae847c6cf534f72655337d0` of [`laion/clap2-small-audioxl-s1B`](https://huggingface.co/laion/clap2-small-audioxl-s1B). `state_dir` and `port` are not used by the indexer; consult the full web service's own configuration documentation before assuming it reads these fields. On platforms lacking a bundled libsndfile, install the system libsndfile runtime.

**Expected smoke result:** three 10-second mono WAVs and six indexed windows. The CLI returns the strongest window per distinct file, with relative source path, start/end in seconds, and cosine similarity (not a probability). English descriptions of audible events work as direct text queries. The output identifies candidates, not exact event boundaries.

## Indexing your own library

Set `library_root` to a mounted, readable library and choose a **new** `index_path` outside it, on a local filesystem supporting hard links. The builder never modifies source files. It scans WAV, FLAC, AIFF/AIF and OGG recursively; other extensions are ignored. Symlinks escaping the library are rejected. Unreadable supported files abort the build instead of silently publishing a partial index. For portable Windows configs, JSON path strings may use forward slashes.

Default windows are 8 seconds every 6 seconds, with a final window aligned to the end. Short files retain their actual length. Override with `build --window 12 --stride 8` (positive stride ≤ window ≤ 30 seconds). This simple builder holds embeddings in RAM; for large libraries, budget for the stacked matrix as well as individual vectors, or index a smaller directory. It publishes only a complete NPZ and refuses overwrites. Choose another filename to rebuild, smoke-test it, then change configuration. There is no automatic rescan or incremental update.

## NPZ compatibility

- `model`: scalar string `hf-hub:laion/clap2-small-audioxl-s1B`.
- `rows`: scalar JSON string encoding `[relative_posix_path, start_frame, frame_count, native_sample_rate]` for each window. Frame counts are per channel, not interleaved samples.
- `vectors`: normalized float32 matrix of shape `(number_of_windows, 512)`, in row order. Read with `np.load(path, allow_pickle=False)`.

The library can move without rebuilding if its internal layout and audio stay unchanged. Rebuild after editing or replacing source audio, since stored frame offsets and embeddings refer to the indexed versions. Keep indexes private: even without audio, they contain filenames and embeddings.
