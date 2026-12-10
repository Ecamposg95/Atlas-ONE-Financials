"""Compatibilidad de hashes de contraseña al pasar a bcrypt 5 directo (sin passlib).

Los hashes de abajo se generaron con la pila anterior (passlib 1.7.4 + bcrypt 3.2.0),
la misma que creó los que hoy están guardados en producción.
"""

import pytest

from app.security.passwords import hash_password, verify_password

HASHES_LEGADOS = [
    ("Secreta123!", "$2b$12$DRi.z2bxcr50KIyf0Ot2S.IZMW0t2R89NKzGJ1yiwyyPZe/QhD/cC"),
    ("Contraseña-ñandú-ÁÉÍ", "$2b$12$PrjfPQRTWfZ3ek5fGpvhAeipJsZOEnbdd8./XvWtmk4oHZS0JCwd6"),
    ("a" * 72, "$2b$12$GU0NhQlMpu3N5h4IrtSKpOpFF7hrPtpI4h7Gxrnw1xWv/Rt6FG9Xm"),
    # Más de 72 bytes: la pila anterior recortaba en silencio; bcrypt 5 lanzaría ValueError.
    ("b" * 100, "$2b$12$dzchz2ektfHtDwZQ7ims7uoIe4N0GvvKgXWaaHSBAoFW9vkgwMCBe"),
    ("ñ" * 50, "$2b$12$7xGZS3SYSzOj.rP8DxoiD.k1a7PsAsN11uqPEbqKqSHlEbItt6WFK"),
]


@pytest.mark.parametrize(("plain", "hashed"), HASHES_LEGADOS)
def test_hashes_legados_siguen_verificando(plain, hashed):
    assert verify_password(plain, hashed)
    if len(plain.encode()) < 72:
        assert not verify_password(plain + "x", hashed)
    else:
        # Contrato heredado: sólo cuentan los primeros 72 bytes.
        assert verify_password(plain + "zzz", hashed)
        assert not verify_password("otra", hashed)


def test_hash_nuevo_es_2b_y_verifica_contrasena_larga():
    larga = "Larga-ñ-" * 20  # > 72 bytes
    hashed = hash_password(larga)
    assert hashed.startswith("$2b$")
    assert verify_password(larga, hashed)
    assert not verify_password("otra contraseña", hashed)


@pytest.mark.parametrize("hashed", ["", "no-es-bcrypt", "$argon2id$v=19$m=65536,t=3,p=4$abc$def"])
def test_hash_invalido_no_verifica_ni_truena(hashed):
    assert verify_password("Secreta123!", hashed) is False
