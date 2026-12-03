"""Whisper goes to the GPU only when it is free, and stays there once it is."""

import pytest

from speech_service.device import DevicePolicy


def policy(mode="auto", free=None, cuda=True):
    return DevicePolicy(mode, 2500, probe=lambda: free, has_cuda=lambda: cuda)


def test_no_gpu_means_cpu():
    assert policy(free=None).choose(None) == "cpu"


def test_a_busy_gpu_means_cpu():
    assert policy(free=1200).choose(None) == "cpu"


def test_a_free_gpu_means_cuda():
    assert policy(free=6000).choose(None) == "cuda"


def test_a_free_gpu_without_cuda_libraries_means_cpu():
    assert policy(free=6000, cuda=False).choose(None) == "cpu"


def test_once_on_the_gpu_its_own_memory_does_not_push_it_off():
    assert policy(free=300).choose("cuda") == "cuda"


def test_cpu_moves_up_when_the_gpu_frees():
    assert policy(free=7000).choose("cpu") == "cuda"


def test_forced_modes_ignore_the_probe():
    assert policy("cpu", free=8000).choose(None) == "cpu"
    assert policy("cuda", free=0).choose(None) == "cuda"


def test_an_unknown_mode_is_refused():
    with pytest.raises(ValueError):
        policy("gpu")
