from __future__ import annotations

import json

from cosyvoice_runtime import PINNED_SOURCE_COMMIT, import_runtime, resolve_runtime_paths


def main() -> None:
    paths = resolve_runtime_paths()
    torch, _, _ = import_runtime(paths)
    device = torch.cuda.get_device_properties(0) if torch.cuda.is_available() else None
    result = {
        "runtime_root": str(paths.root),
        "source": str(paths.source),
        "source_commit_expected": PINNED_SOURCE_COMMIT,
        "model": str(paths.model),
        "torch": torch.__version__,
        "cuda_runtime": torch.version.cuda,
        "cuda_available": torch.cuda.is_available(),
        "gpu": device.name if device else None,
        "compute_capability": f"{device.major}.{device.minor}" if device else None,
        "vram_mb": round(device.total_memory / (1024 * 1024), 2) if device else None,
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
