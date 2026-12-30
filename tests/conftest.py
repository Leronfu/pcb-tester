"""Configuração comum dos testes."""

import pytest


@pytest.fixture(autouse=True)
def _casa_isolada(tmp_path_factory, monkeypatch):
    """Os testes nunca escrevem no ~/.pcbsim de quem os corre (espaço de trabalho,
    índice de componentes, fichas do utilizador) nem no ~/Documents/pcbsim-placas."""
    monkeypatch.setenv("PCBSIM_CASA", str(tmp_path_factory.mktemp("casa")))
    monkeypatch.setenv("PCBSIM_ESPACO", str(tmp_path_factory.mktemp("espaco")))


@pytest.fixture(autouse=True)
def _sem_a_biblioteca_oficial(monkeypatch):
    """Nenhum teste pergunta nada à biblioteca oficial de modelos 3D do KiCad (na internet)."""
    from pcbsim import modelos3d

    monkeypatch.setattr(modelos3d, "OFICIAL", "http://127.0.0.1:9/")  # ninguém responde: como sem rede
