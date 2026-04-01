# Wakeword Training Automation

Edit one file:

- [wakeword_training_request.json](/C:/Mindmate/settings/wakeword_training_request.json)

Then run:

```powershell
cd C:\Mindmate
.\.venv\Scripts\Activate.ps1
python .\scripts\run_wakeword_training.py
```

What the script does:

1. Reads the JSON request.
2. Generates a training YAML for openWakeWord.
3. Writes the YAML into the WSL openWakeWord workspace.
4. Runs `generate_clips`, `augment_clips`, and `train_model` in WSL.
5. Copies the final `.onnx` model back into [models/wakewords](/C:/Mindmate/models/wakewords).

Useful request fields:

- `experiment_name`: output model name
- `target_phrases`: multiple pronunciation spellings to train together
- `custom_negative_phrases`: phrases you want treated as hard negatives
- `n_samples`, `n_samples_val`: lower these for fast experiments
- `steps`: choose `generate`, `augment`, `train`

Recommended workflow:

- Fast experiment: `3000 / 300`
- Final run: `20000 / 2000`
- Train separate variants first:
  - English-like: `mind mate`, `mindmate`
  - Korean-style romanized: `ma in deu me i teu`, `ma indeu meiteu`
  - Hybrid: mix both sets
