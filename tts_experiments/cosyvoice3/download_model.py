from __future__ import annotations

from huggingface_hub import snapshot_download

from cosyvoice_runtime import MODEL_ID, resolve_runtime_paths


def main() -> None:
    paths = resolve_runtime_paths()
    paths.model.parent.mkdir(parents=True, exist_ok=True)
    downloaded = snapshot_download(
        repo_id=MODEL_ID,
        local_dir=paths.model,
    )
    print(downloaded)


if __name__ == "__main__":
    main()
