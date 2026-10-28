"""공개 checkout에서도 기존 모델 경로와 명시적 로컬 경로를 구분한다."""
from pathlib import Path
import pytest
from proactive_v1.tests.test_visual_intent_live import tmp_path


def test_unset_or_empty_override_preserves_both_existing_defaults(monkeypatch):
    from proactive_v1.model_paths import qwen4b_model_path
    monkeypatch.delenv('MINDMATE_VLM_MODEL_PATH',raising=False)
    assert qwen4b_model_path('Qwen/Qwen3-VL-4B-Instruct')=='Qwen/Qwen3-VL-4B-Instruct'
    monkeypatch.setenv('MINDMATE_VLM_MODEL_PATH','  ')
    assert qwen4b_model_path(Path('existing/snapshot'))==str(Path('existing/snapshot'))


def test_override_resolves_relative_to_project_not_working_directory(tmp_path,monkeypatch):
    from proactive_v1 import model_paths
    directory=tmp_path/'weights';directory.mkdir()
    monkeypatch.setattr(model_paths,'ROOT',tmp_path)
    monkeypatch.setenv('MINDMATE_VLM_MODEL_PATH','weights')
    assert model_paths.qwen4b_model_path('old')==str(directory.resolve())
    monkeypatch.setenv('MINDMATE_VLM_MODEL_PATH',str(directory.resolve()))
    assert model_paths.qwen4b_model_path('old')==str(directory.resolve())


def test_missing_override_fails_instead_of_downloading_or_falling_back(tmp_path,monkeypatch):
    from proactive_v1.model_paths import qwen4b_model_path
    monkeypatch.setenv('MINDMATE_VLM_MODEL_PATH',str(tmp_path/'missing'))
    with pytest.raises(FileNotFoundError):qwen4b_model_path('Qwen/Qwen3-VL-4B-Instruct')
