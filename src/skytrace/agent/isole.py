"""Une requete de visiteur, dans un processus a part.

POURQUOI. La limite memoire de DuckDB ne compte que ses tampons. Une fonction
scalaire y echappe : `select repeat('a', 1000000000)` est un SELECT valide, lit
zero fichier, et fait allouer un gigaoctet au processus. Dans celui du site,
trois lignes de ce genre suffisaient a le faire tomber pour tout le monde. Une
liste de fonctions interdites ne tient pas (`repeat`, `lpad`, `printf`,
`format`, `range`, `replace` imbrique...) : on borne donc le processus.

Ce fichier est execute seul, par son chemin, dans un interpreteur isole et un
environnement VIDE : les cles du deploiement n'y existent pas. Il ne depend que
de DuckDB et de pyarrow. Le parent (`Sandbox.run`) surveille sa memoire et son
temps, et le tue au besoin.

Protocole : un JSON sur l'entree standard ; en sortie, une ligne JSON, puis le
resultat au format Arrow si tout va bien.
"""

from __future__ import annotations

import io
import json
import sys
import threading


def ouvrir(base: str, *, memoire: str, fils: int):
    """Une connexion qui ne peut que lire `base`, et rien d'autre."""
    import duckdb

    # Une instance DuckDB en memoire, a laquelle l'entrepot est ATTACHE en
    # lecture seule. L'ouvrir directement partageait l'instance du reste du
    # processus : DuckDB refuse alors deux configurations differentes pour un
    # meme fichier, et une question au copilote echouait des qu'un autre
    # visiteur chargeait le radar (et inversement).
    connexion = duckdb.connect(
        ":memory:",
        config={
            # Une fonction inconnue declenchait l'installation automatique
            # d'une extension (httpfs pour `current_setting('s3_...')`).
            # L'acces externe coupe la faisait echouer ; on ne la tente
            # plus du tout.
            "autoinstall_known_extensions": False,
            "autoload_known_extensions": False,
            "allow_community_extensions": False,
            "allow_persistent_secrets": False,
            "memory_limit": memoire,
            "threads": fils,
        },
    )
    try:
        # Le chemin vient de la configuration, jamais du visiteur ; ATTACH
        # n'accepte pas de parametre lie, les apostrophes sont doublees.
        chemin = base.replace("'", "''")
        tronc = base.replace("\\", "/").rsplit("/", 1)[-1].rsplit(".", 1)[0]
        nom = '"' + tronc.replace('"', '""') + '"'
        connexion.execute(f"ATTACH '{chemin}' AS {nom} (READ_ONLY)")
        connexion.execute(f"USE {nom}")
        connexion.execute("SET TimeZone = 'UTC'")
        # Une fois l'entrepot attache, plus aucun fichier n'est accessible.
        connexion.execute("SET enable_external_access = false")
        # Plus aucun reglage modifiable pour le reste de la session.
        connexion.execute("SET lock_configuration = true")
    except Exception:
        connexion.close()
        raise
    return connexion


def _repondre(entete: dict, corps: bytes = b"") -> None:
    sys.stdout.buffer.write(json.dumps(entete).encode("utf-8") + b"\n" + corps)
    sys.stdout.buffer.flush()


def principal() -> None:
    demande = json.loads(sys.stdin.buffer.read())
    # L'interpreteur isole ignore les chemins ajoutes par le parent.
    sys.path.extend(p for p in demande["chemins"] if p not in sys.path)
    import duckdb
    import pyarrow as pa

    try:
        with ouvrir(demande["base"], memoire=demande["memoire"], fils=demande["fils"]) as c:
            minuterie = threading.Timer(demande["delai"], c.interrupt)
            minuterie.daemon = True
            minuterie.start()
            try:
                table = c.execute(demande["sql"]).to_arrow_table()
            finally:
                minuterie.cancel()
        if table.nbytes > demande["octets"]:
            _repondre({"erreur": "volume"})
            return
        tampon = io.BytesIO()
        with pa.ipc.new_stream(tampon, table.schema) as flux:
            flux.write_table(table)
        _repondre({"erreur": None}, tampon.getvalue())
    except duckdb.InterruptException:
        _repondre({"erreur": "delai"})
    except (duckdb.OutOfMemoryException, MemoryError, pa.ArrowMemoryError):
        _repondre({"erreur": "memoire"})
    except duckdb.Error as exc:
        _repondre({"erreur": "duckdb", "message": f"{type(exc).__name__}: {exc}"})
    except Exception as exc:  # noqa: BLE001 - jamais de trace vers le visiteur
        _repondre({"erreur": "autre", "message": type(exc).__name__})


if __name__ == "__main__":
    principal()
