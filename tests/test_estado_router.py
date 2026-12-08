"""T1: la ACL de PC1 se interpreta por orden de secuencia, no por substring."""

from __future__ import annotations

from herramientas.estado_router import analizar_acl_pc1, analizar_acls_hosts

GRUPO_APLICADO = " ip access-group NETAGENT_PC1 out"
GRUPO_AUSENTE = ""


def test_deny_antes_del_permit_any_bloquea() -> None:
    reglas = """
Extended IP access list NETAGENT_PC1
    10 deny ip host 192.168.10.10 any (26 matches)
    20 permit ip any any
"""
    acl = analizar_acl_pc1(reglas, GRUPO_APLICADO)

    assert acl["ace"] == "deny"
    assert acl["regla_pc1"] == "deny"
    assert acl["secuencia_pc1"] == 10
    assert acl["secuencia_catch_all"] == 20
    assert acl["orden_valido"] is True
    assert acl["internet_permitido"] is False


def test_permit_antes_del_permit_any_permite() -> None:
    reglas = """
Extended IP access list NETAGENT_PC1
    10 permit ip host 192.168.10.10 any
    20 permit ip any any
"""
    acl = analizar_acl_pc1(reglas, GRUPO_APLICADO)

    assert acl["ace"] == "permit"
    assert acl["orden_valido"] is True
    assert acl["internet_permitido"] is True


def test_deny_despues_del_permit_any_no_es_efectivo() -> None:
    """El bug original: la regla existe, pero el catch-all la tapa."""
    reglas = """
Extended IP access list NETAGENT_PC1
    20 permit ip any any (5 matches)
    30 deny ip host 192.168.10.10 any
"""
    acl = analizar_acl_pc1(reglas, GRUPO_APLICADO)

    assert acl["regla_pc1"] == "deny"
    assert acl["orden_valido"] is False
    assert acl["ace"] == "permit"
    assert acl["internet_permitido"] is True


def test_reglas_contradictorias_quedan_indeterminadas() -> None:
    reglas = """
Extended IP access list NETAGENT_PC1
    10 permit ip host 192.168.10.10 any
    20 deny ip host 192.168.10.10 any
    30 permit ip any any
"""
    acl = analizar_acl_pc1(reglas, GRUPO_APLICADO)

    assert acl["regla_pc1"] == "indeterminado"
    assert acl["ace"] == "indeterminado"
    assert acl["internet_permitido"] is None


def test_acl_sin_aplicar_no_filtra() -> None:
    reglas = """
Extended IP access list NETAGENT_PC1
    10 deny ip host 192.168.10.10 any
    20 permit ip any any
"""
    acl = analizar_acl_pc1(reglas, GRUPO_AUSENTE)

    assert acl["aplicada"] is False
    assert acl["internet_permitido"] is True


def test_acl_aplicada_sin_regla_de_pc1_cae_en_deny_implicito() -> None:
    reglas = """
Extended IP access list NETAGENT_PC1
    10 permit ip host 192.168.10.20 any
"""
    acl = analizar_acl_pc1(reglas, GRUPO_APLICADO)

    assert acl["regla_pc1"] is None
    assert acl["ace"] is None
    assert acl["internet_permitido"] is False


def test_acl_compartida_reporta_el_estado_de_cada_host() -> None:
    reglas = """
Extended IP access list NETAGENT_PC1
    10 deny ip host 192.168.10.10 any (12 matches)
    20 permit ip host 192.168.20.10 any
    30 deny ip host 192.168.30.10 any
    100 permit ip any any
"""
    acls = analizar_acls_hosts(reglas, GRUPO_APLICADO)

    assert acls["192.168.10.10"]["alias"] == "PC1"
    assert acls["192.168.10.10"]["internet_permitido"] is False
    assert acls["192.168.20.10"]["alias"] == "PC-ADMIN"
    assert acls["192.168.20.10"]["internet_permitido"] is True
    assert acls["192.168.30.10"]["alias"] == "PC-SRV30"
    assert acls["192.168.30.10"]["internet_permitido"] is False
