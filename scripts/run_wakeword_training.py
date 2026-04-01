from __future__ import annotations

import argparse
import json
import shlex
import shutil
import subprocess
from pathlib import Path, PurePosixPath
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_REQUEST_PATH = PROJECT_ROOT / "settings" / "wakeword_training_request.json"
GENERATED_CONFIG_DIR = PROJECT_ROOT / "settings" / "wakeword_training_generated"
DEFAULT_WINDOWS_MODEL_DIR = PROJECT_ROOT / "models" / "wakewords"


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Generate an openWakeWord training YAML from a single JSON request and optionally run training in WSL."
    )
    parser.add_argument(
        "--request",
        type=Path,
        default=DEFAULT_REQUEST_PATH,
        help="Path to the JSON training request file.",
    )
    parser.add_argument(
        "--write-only",
        action="store_true",
        help="Only generate the YAML file. Do not run WSL training commands.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the generated YAML path and WSL commands without executing them.",
    )
    args = parser.parse_args()

    request = load_request(args.request)
    generated = build_generated_paths(request)
    yaml_text = render_training_yaml(request, generated)

    GENERATED_CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    generated["yaml_windows_path"].write_text(yaml_text, encoding="utf-8")
    ensure_wsl_training_dirs(request, generated)
    apply_wsl_compatibility_patches(request)
    write_text_to_unc(generated["yaml_unc_path"], yaml_text)

    print(f"[request] {args.request}")
    print(f"[yaml/windows] {generated['yaml_windows_path']}")
    print(f"[yaml/wsl] {generated['yaml_wsl_path']}")

    commands = build_wsl_commands(request, generated)
    if args.dry_run or args.write_only:
        for command in commands:
            print(f"[wsl] {command}")
        return 0

    for command in commands:
        run_wsl_command(request["wsl"]["distro"], command)

    if request["copy_to_windows"] and "train" in request["steps"]:
        copy_model_to_windows(request, generated)

    print("[done] wakeword training automation finished.")
    return 0


def load_request(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(f"Training request file not found: {path}")

    data = json.loads(path.read_text(encoding="utf-8"))
    experiment_name = str(data.get("experiment_name", "")).strip()
    target_phrases = [str(item).strip() for item in data.get("target_phrases", []) if str(item).strip()]
    if not experiment_name:
        raise ValueError("experiment_name is required.")
    if not target_phrases:
        raise ValueError("target_phrases must contain at least one phrase.")

    wsl = data.get("wsl", {})
    request = {
        "experiment_name": experiment_name,
        "target_phrases": target_phrases,
        "custom_negative_phrases": [
            str(item).strip() for item in data.get("custom_negative_phrases", []) if str(item).strip()
        ],
        "n_samples": int(data.get("n_samples", 20000)),
        "n_samples_val": int(data.get("n_samples_val", 2000)),
        "tts_batch_size": int(data.get("tts_batch_size", 50)),
        "augmentation_batch_size": int(data.get("augmentation_batch_size", 16)),
        "augmentation_rounds": int(data.get("augmentation_rounds", 1)),
        "layer_size": int(data.get("layer_size", 32)),
        "steps": normalize_steps(data.get("steps", ["generate", "augment", "train"])),
        "copy_to_windows": bool(data.get("copy_to_windows", True)),
        "windows_model_dir": Path(data.get("windows_model_dir", str(DEFAULT_WINDOWS_MODEL_DIR))),
        "windows_model_output_name": str(
            data.get("windows_model_output_name", f"{experiment_name}.onnx")
        ).strip(),
        "target_false_positives_per_hour": float(data.get("target_false_positives_per_hour", 0.5)),
        "max_negative_weight": int(data.get("max_negative_weight", 1500)),
        "background_paths_duplication_rate": [
            int(item) for item in data.get("background_paths_duplication_rate", [1])
        ],
        "wsl": {
            "distro": str(wsl.get("distro", "Ubuntu-22.04")).strip(),
            "openwakeword_root": str(
                wsl.get("openwakeword_root", "/home/johangjoo/mindmate_project/openWakeWord")
            ).strip(),
            "piper_sample_generator_path": str(
                wsl.get("piper_sample_generator_path", "/home/johangjoo/mindmate_project/piper-sample-generator")
            ).strip(),
            "conda_init": str(
                wsl.get("conda_init", "/home/johangjoo/miniconda3/etc/profile.d/conda.sh")
            ).strip(),
            "conda_env": str(wsl.get("conda_env", "oww")).strip(),
            "rir_paths": [
                str(item).strip()
                for item in wsl.get(
                    "rir_paths",
                    ["/home/johangjoo/mindmate_project/openWakeWord/openwakeword/resources/rir_datasets"],
                )
                if str(item).strip()
            ],
            "background_paths": [
                str(item).strip()
                for item in wsl.get(
                    "background_paths",
                    ["/home/johangjoo/mindmate_project/openWakeWord/openwakeword/resources/background_noises"],
                )
                if str(item).strip()
            ],
            "false_positive_validation_data_path": str(
                wsl.get(
                    "false_positive_validation_data_path",
                    "/home/johangjoo/mindmate_project/openWakeWord/validation_set_features.npy",
                )
            ).strip(),
            "feature_data_file": str(
                wsl.get(
                    "feature_data_file",
                    "/home/johangjoo/mindmate_project/openWakeWord/openwakeword_features_ACAV100M_2000_hrs_16bit.npy",
                )
            ).strip(),
        },
    }
    return request


def normalize_steps(raw_steps: Any) -> list[str]:
    allowed = {"generate", "augment", "train"}
    steps = [str(step).strip().lower() for step in raw_steps if str(step).strip()]
    invalid = [step for step in steps if step not in allowed]
    if invalid:
        raise ValueError(f"Unsupported steps: {', '.join(invalid)}")
    return steps


def build_generated_paths(request: dict[str, Any]) -> dict[str, Path | str]:
    experiment_name = request["experiment_name"]
    wsl_root = PurePosixPath(request["wsl"]["openwakeword_root"])
    yaml_wsl_path = str(wsl_root / "training_configs" / f"{experiment_name}.yaml")
    yaml_unc_path = linux_to_unc_path(request["wsl"]["distro"], yaml_wsl_path)
    model_wsl_path = str(wsl_root / "models" / f"{experiment_name}.onnx")
    model_unc_path = linux_to_unc_path(request["wsl"]["distro"], model_wsl_path)

    return {
        "yaml_windows_path": GENERATED_CONFIG_DIR / f"{experiment_name}.yaml",
        "yaml_wsl_path": yaml_wsl_path,
        "yaml_unc_path": yaml_unc_path,
        "model_wsl_path": model_wsl_path,
        "model_unc_path": model_unc_path,
    }


def render_training_yaml(request: dict[str, Any], generated: dict[str, Path | str]) -> str:
    wsl = request["wsl"]
    lines: list[str] = [
        f'model_name: "{request["experiment_name"]}"',
        "",
        "target_phrase:",
        *[f'  - "{phrase}"' for phrase in request["target_phrases"]],
    ]
    if request["custom_negative_phrases"]:
        lines.extend(
            [
                "",
                "custom_negative_phrases:",
                *[f'  - "{phrase}"' for phrase in request["custom_negative_phrases"]],
            ]
        )
    else:
        lines.extend(["", "custom_negative_phrases: []"])

    lines.extend(
        [
            "",
            f'n_samples: {request["n_samples"]}',
            f'n_samples_val: {request["n_samples_val"]}',
            "",
            f'tts_batch_size: {request["tts_batch_size"]}',
            f'augmentation_batch_size: {request["augmentation_batch_size"]}',
            "",
            f'piper_sample_generator_path: "{wsl["piper_sample_generator_path"]}"',
            f'output_dir: "{PurePosixPath(wsl["openwakeword_root"]) / "models"}"',
            "",
            "rir_paths:",
            *[f'  - "{path}"' for path in wsl["rir_paths"]],
            "",
            "background_paths:",
            *[f'  - "{path}"' for path in wsl["background_paths"]],
            "",
            "background_paths_duplication_rate:",
            *[f"  - {rate}" for rate in request["background_paths_duplication_rate"]],
            "",
            f'false_positive_validation_data_path: "{wsl["false_positive_validation_data_path"]}"',
            "",
            f'augmentation_rounds: {request["augmentation_rounds"]}',
            "",
            "feature_data_files:",
            f'  ACAV100M_sample: "{wsl["feature_data_file"]}"',
            "",
            "batch_n_per_class:",
            "  ACAV100M_sample: 1024",
            "  adversarial_negative: 50",
            "  positive: 50",
            "",
            'model_type: "dnn"',
            f'layer_size: {request["layer_size"]}',
            "",
            "steps: 50000",
            f'max_negative_weight: {request["max_negative_weight"]}',
            f'target_false_positives_per_hour: {request["target_false_positives_per_hour"]}',
            "",
        ]
    )
    return "\n".join(lines)


def ensure_wsl_training_dirs(request: dict[str, Any], generated: dict[str, Path | str]) -> None:
    distro = request["wsl"]["distro"]
    yaml_dir = shlex.quote(str(PurePosixPath(str(generated["yaml_wsl_path"])).parent))
    model_dir = shlex.quote(str(PurePosixPath(request["wsl"]["openwakeword_root"]) / "models"))
    command = f"mkdir -p {yaml_dir} {model_dir}"
    run_wsl_command(distro, command)


def apply_wsl_compatibility_patches(request: dict[str, Any]) -> None:
    distro = request["wsl"]["distro"]
    piper_generate_path = linux_to_unc_path(
        distro,
        str(PurePosixPath(request["wsl"]["piper_sample_generator_path"]) / "generate_samples.py"),
    )
    patch_text_file(
        piper_generate_path,
        replacements=[
            ("import torchaudiomo", "import torchaudio"),
            ("model = torch.load(model_path)", "model = torch.load(model_path, weights_only=False)"),
        ],
    )

    site_packages_path = capture_wsl_command(
        distro,
        (
            f"source {shlex.quote(request['wsl']['conda_init'])} && "
            f"conda activate {shlex.quote(request['wsl']['conda_env'])} && "
            "python -c \"import site; print(site.getsitepackages()[0])\""
        ),
    ).strip().splitlines()[-1]
    dp_model_path = linux_to_unc_path(
        distro,
        str(PurePosixPath(site_packages_path) / "dp" / "model" / "model.py"),
    )
    patch_text_file(
        dp_model_path,
        replacements=[
            (
                "checkpoint = torch.load(checkpoint_path, map_location=device)",
                "checkpoint = torch.load(checkpoint_path, map_location=device, weights_only=False)",
            )
        ],
    )


def build_wsl_commands(request: dict[str, Any], generated: dict[str, Path | str]) -> list[str]:
    wsl = request["wsl"]
    yaml_path = shlex.quote(str(generated["yaml_wsl_path"]))
    root = shlex.quote(wsl["openwakeword_root"])
    conda_init = shlex.quote(wsl["conda_init"])
    conda_env = shlex.quote(wsl["conda_env"])

    base = f"source {conda_init} && conda activate {conda_env} && cd {root}"
    commands: list[str] = [
        (
            f"{base} && "
            "python -c \"import webrtcvad\" >/dev/null 2>&1 || pip install webrtcvad-wheels && "
            "python -c \"import dp\" >/dev/null 2>&1 || pip install deep-phonemizer==0.0.19 && "
            "python -c \"import onnx\" >/dev/null 2>&1 || pip install onnx"
        )
    ]
    if "generate" in request["steps"]:
        commands.append(f"{base} && python openwakeword/train.py --training_config {yaml_path} --generate_clips")
    if "augment" in request["steps"]:
        commands.append(f"{base} && python openwakeword/train.py --training_config {yaml_path} --augment_clips")
    if "train" in request["steps"]:
        commands.append(f"{base} && python openwakeword/train.py --training_config {yaml_path} --train_model")
    return commands


def copy_model_to_windows(request: dict[str, Any], generated: dict[str, Path | str]) -> None:
    source = Path(generated["model_unc_path"])
    if not source.exists():
        raise FileNotFoundError(f"Trained ONNX model not found in WSL: {generated['model_wsl_path']}")

    destination_dir = request["windows_model_dir"]
    destination_dir.mkdir(parents=True, exist_ok=True)
    destination = destination_dir / request["windows_model_output_name"]
    shutil.copy2(source, destination)
    print(f"[model/windows] {destination}")


def write_text_to_unc(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def linux_to_unc_path(distro: str, linux_path: str) -> Path:
    suffix = str(PurePosixPath(linux_path)).replace("/", "\\")
    return Path(f"\\\\wsl.localhost\\{distro}{suffix}")


def patch_text_file(path: Path, replacements: list[tuple[str, str]]) -> None:
    if not path.exists():
        return

    text = path.read_text(encoding="utf-8")
    original = text
    for old, new in replacements:
        if old in text:
            text = text.replace(old, new)
    if text != original:
        path.write_text(text, encoding="utf-8")


def capture_wsl_command(distro: str, command: str) -> str:
    completed = subprocess.run(
        ["wsl", "-d", distro, "bash", "-lc", command],
        check=False,
        text=True,
        capture_output=True,
    )
    if completed.returncode != 0:
        raise RuntimeError(f"WSL command failed ({completed.returncode}): {command}\n{completed.stderr}")
    return completed.stdout


def run_wsl_command(distro: str, command: str) -> None:
    completed = subprocess.run(
        ["wsl", "-d", distro, "bash", "-lc", command],
        check=False,
        text=True,
    )
    if completed.returncode != 0:
        raise RuntimeError(f"WSL command failed ({completed.returncode}): {command}")


if __name__ == "__main__":
    raise SystemExit(main())
