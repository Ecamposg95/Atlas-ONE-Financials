import bcrypt

# Hash con bcrypt directo (pyca/bcrypt). Antes iba por passlib, que dejó de
# mantenerse en 2020; su nombre en PyPI lo publica hoy un fork de terceros, así
# que se quitó. Los hashes guardados ($2b$12$) verifican igual.
#
# bcrypt sólo usa los primeros 72 bytes. Con passlib 1.7 + bcrypt 3.2 el recorte
# era silencioso; bcrypt>=5 lanza ValueError si la contraseña es más larga. Se
# recorta aquí, en bytes UTF-8, igual que antes, para que los hashes guardados de
# contraseñas largas sigan verificando y el login no falle con 500.
_BCRYPT_MAX_BYTES = 72
_BCRYPT_ROUNDS = 12


def _bcrypt_secret(plain: str) -> bytes:
    return plain.encode("utf-8")[:_BCRYPT_MAX_BYTES]


def hash_password(plain: str) -> str:
    return bcrypt.hashpw(_bcrypt_secret(plain), bcrypt.gensalt(rounds=_BCRYPT_ROUNDS)).decode("ascii")


def verify_password(plain: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(_bcrypt_secret(plain), hashed.encode("ascii"))
    except (ValueError, UnicodeEncodeError):
        # Hash vacío o con formato que no es bcrypt: no verifica.
        return False
