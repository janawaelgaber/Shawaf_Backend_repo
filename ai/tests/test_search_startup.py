"""The first real search has the same client deadline as later queries."""

from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from ai.api.main import app
from ai.contracts.errors import PackageError
from ai.packages import search


def test_unconnected_startup_keeps_models_optional(monkeypatch):
    monkeypatch.setenv("PACKAGE_MODE", "unconnected")
    load = Mock(side_effect=AssertionError("unexpected model import"))
    monkeypatch.setattr(search, "load_vendor", load)
    with TestClient(app):
        load.assert_not_called()


def test_real_startup_warms_text_before_serving(monkeypatch):
    from ai.packages.vendor.nlp import encoder

    monkeypatch.setenv("PACKAGE_MODE", "real")
    load = Mock()
    model = Mock()
    monkeypatch.setattr(search, "load_vendor", load)
    monkeypatch.setattr(encoder, "get_encoder", lambda: model)
    with TestClient(app):
        load.assert_called_once_with("search")
        model.text.assert_called_once()
        assert len(model.text.call_args.args[0]) == 1


def test_real_startup_rejects_unverified_package_before_loading_weights(monkeypatch):
    from ai.packages.vendor.nlp import encoder

    monkeypatch.setenv("PACKAGE_MODE", "real")
    error = PackageError("MODELS_NOT_CONNECTED", "unverified model")
    monkeypatch.setattr(search, "load_vendor", Mock(side_effect=error))
    get_encoder = Mock()
    monkeypatch.setattr(encoder, "get_encoder", get_encoder)
    with pytest.raises(PackageError), TestClient(app):
        pytest.fail("An unverified vendor package was loaded")
    get_encoder.assert_not_called()
