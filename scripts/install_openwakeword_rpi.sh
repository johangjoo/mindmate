#!/usr/bin/env bash
set -euo pipefail

python -m pip install --upgrade pip
python -m pip install python-dotenv==1.1.1 sounddevice==0.5.5 websockets==15.0.1
python -m pip install onnxruntime==1.24.4 scipy==1.17.1 scikit-learn==1.8.0
python -m pip install --no-deps openwakeword==0.6.0
