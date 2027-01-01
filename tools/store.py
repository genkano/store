"""Les règles du magasin : ce qu'une demande change, ce qui est sensible, qui doit relire.

Lancé par les workflows, toujours dans sa version de `main`. Il ne fait que lire
le code d'une extension : il ne le compile pas et ne l'exécute pas.
"""

import base64
import json
import os
import re
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parent.parent
ORGANIZATION = "genkano"
MARK = "<!-- controles -->"
CHECKS, REVIEW = "Contrôles", "Relecture"
BOT = "github-actions[bot]"
# Ces licences permettent à chacun de lire, compiler et redistribuer l'extension.
LICENSES = {
    "0BSD", "AGPL-3.0", "AGPL-3.0-only", "AGPL-3.0-or-later", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause",
    "BSL-1.0", "EUPL-1.2", "GPL-2.0-only", "GPL-2.0-or-later", "GPL-3.0", "GPL-3.0-only", "GPL-3.0-or-later",
    "ISC", "LGPL-3.0-only", "LGPL-3.0-or-later", "MIT", "MPL-2.0", "Unlicense", "Zlib",
}  # fmt: skip
# Ce qui touche à la sécurité ou à la vie privée des personnes.
SENSITIVE_VALUES = {"lock": "les serrures", "lock_jammed": "les serrures", "occupancy": "la présence"}
SENSITIVE_RIGHTS = {
    "place": "l'endroit de la maison",
    "network": "le réseau",
    "mqtt": "le courtier MQTT",
    "matter": "le serveur Matter",
    "esphome": "les appareils ESPHome",
    "automation": "l'exécution des automatisations",
    "local": "des appareils du réseau de la maison",
    "account": "un compte en ligne",
    "live": "l'image des caméras",
    "bluetooth": "des appareils Bluetooth",
}
# Tout autre droit, donné par une version de Genkano plus récente que ce fichier, est sensible.
ORDINARY_RIGHTS = {"read", "control", "history", "provide"}


class Refused(Exception):
    """La demande ne peut pas être acceptée telle quelle."""


# --- Les règles, sans réseau ---


def read_listing(text):
    """Lit une fiche. Ses valeurs vont ensuite dans des commandes : rien d'inattendu ne passe."""
    try:
        listing = json.loads(text)
    except ValueError as error:
        raise Refused(f"la fiche n'est pas du JSON : {error}") from None
    fields = {
        "repository": r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_][A-Za-z0-9._-]*",
        "path": r"\.|[A-Za-z0-9_][A-Za-z0-9._-]*(/[A-Za-z0-9_][A-Za-z0-9._-]*)*",
        "version": r"(0|[1-9][0-9]{0,8})(\.(0|[1-9][0-9]{0,8})){2}",
        "commit": r"[0-9a-f]{40}",
    }
    if not isinstance(listing, dict) or set(listing) != {*fields, "maintainers"}:
        raise Refused(f"la fiche contient exactement : {', '.join(fields)}, maintainers")
    for field, shape in fields.items():
        if not isinstance(listing[field], str) or not re.fullmatch(shape, listing[field]):
            raise Refused(f"« {field} » n'est pas valable")
    people = listing["maintainers"]
    login = r"[A-Za-z0-9][A-Za-z0-9-]{0,38}"
    if not isinstance(people, list) or not people or not all(isinstance(p, str) and re.fullmatch(login, p) for p in people):
        raise Refused("« maintainers » est une liste d'au moins un compte GitHub")
    return listing


def number(version):
    return [int(part) for part in version.split(".")]


def what_changes(files):
    """(sorte, extension) d'une demande, d'après ses fichiers et leur changement."""
    listings = [(name, status) for name, status in files if name.startswith("extensions/")]
    if not listings:
        return "rules", None
    if len(files) != 1:
        raise Refused("une demande change une seule fiche, et rien d'autre")
    [(name, status)] = listings
    found = re.fullmatch(r"extensions/([a-z0-9][a-z0-9-]{0,49})\.json", name)
    if not found:
        raise Refused("une fiche s'appelle extensions/IDENTIFIANT.json")
    if status not in ("added", "modified", "removed"):
        raise Refused("une fiche ne se renomme pas : l'identifiant d'une extension ne change jamais")
    return ("withdrawal" if status == "removed" else "extension"), found[1]


def asked(permissions):
    """Chaque droit demandé, un par un : (droit, valeur)."""
    for right, value in permissions.items():
        if value is True:
            yield right, None
        elif isinstance(value, list):
            yield from ((right, item) for item in value)
        elif value:
            yield right, json.dumps(value, ensure_ascii=False, sort_keys=True)


def why_sensitive(listing, base, permissions, published, author):
    """Pourquoi cette version attend une relecture. Vide : elle sort seule.

    `base` est la fiche acceptée et `published` les droits de la version du magasin.
    """
    reasons = []
    if base is None or published is None:
        reasons.append("première version dans le magasin")
    else:
        new = set(asked(permissions)) - set(asked(published))
        if new:
            reasons.append("nouvelle permission : " + ", ".join(sorted(right_name(*right) for right in new)))
    if base is not None:
        if any(listing[field] != base[field] for field in ("repository", "path", "maintainers")):
            reasons.append("changement d'auteur ou de dépôt")
        if author.lower() not in lower(base["maintainers"]):
            reasons.append(f"demande de {author}, qui ne maintient pas l'extension")
    unusual = {right for right, _ in asked(permissions)} - ORDINARY_RIGHTS
    touched = {SENSITIVE_RIGHTS.get(right, f"« {right} »") for right in unusual}
    touched |= {SENSITIVE_VALUES[value] for _, value in asked(permissions) if value in SENSITIVE_VALUES}
    if touched:
        reasons.append("touche à " + ", ".join(sorted(touched)))
    return reasons


def right_name(right, value):
    return right if value is None else f"{right} {value}"


def lower(people):
    return {person.lower() for person in people}


def approvals(reviews, reviewers, excluded, head):
    """(accords, refus) : le dernier avis de chaque relecteur. Un accord vaut pour un seul commit."""
    latest = {}
    for review in reviews:
        person = ((review["user"] or {}).get("login") or "").lower()
        if person in lower(reviewers) and review["state"] in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED"):
            latest[person] = review
    refused = {person for person, review in latest.items() if review["state"] == "CHANGES_REQUESTED"}
    agreed = {
        person
        for person, review in latest.items()
        if review["state"] == "APPROVED" and review["commit_id"] == head and person not in lower(excluded)
    }
    return agreed, refused


def needed(kind, author, reviewers, maintainers):
    """Combien de relecteurs doivent accepter."""
    if kind == "simple":
        return 0
    if kind == "withdrawal":
        # Il faut aller vite : un relecteur suffit, et l'auteur peut retirer la sienne.
        return 0 if author.lower() in lower(reviewers) | lower(maintainers) else 1
    return 2


def withdraw(catalog, listed):
    """Retire du catalogue les extensions sans fiche. Les maisons arrêtent leurs programmes déjà publiés."""
    programs = catalog.setdefault("programs", {})
    withdrawn = set(catalog.get("withdrawn", []))
    for name in [name for name in programs if name not in listed]:
        withdrawn |= set(programs.pop(name))
    catalog["withdrawn"] = sorted(withdrawn)
    catalog["extensions"] = [offer for offer in catalog["extensions"] if offer["manifest"]["id"] in listed]


def record(catalog, name, offer):
    """Retient ce programme publié. Accepté de nouveau, il n'est plus retiré."""
    known = catalog["programs"].setdefault(name, [])
    if offer["sha256"] not in known:
        known.append(offer["sha256"])
    catalog["withdrawn"] = [program for program in catalog["withdrawn"] if program != offer["sha256"]]


def badge(listing, agreed):
    if listing["repository"].split("/")[0].lower() == ORGANIZATION:
        return "official"
    return "verified" if len(agreed) >= 2 else "checked"


def check_license(expression):
    """Une licence libre, écrite comme dans Cargo.toml."""
    if not isinstance(expression, str):
        raise Refused("Cargo.toml n'indique pas de licence")
    choices = [re.split(r"\s+AND\s+", choice) for choice in re.split(r"\s+OR\s+|/", expression.strip())]
    if not any(all(name.strip("() ") in LICENSES for name in choice) for choice in choices):
        raise Refused(f"licence non reconnue : {expression[:60]}")
    return expression


# --- Le code d'une extension, lu sans être exécuté ---


def git(*arguments, folder=None):
    done = subprocess.run(["git", *arguments], cwd=folder, capture_output=True, text=True, check=False)
    return done.stdout if done.returncode == 0 else None


def inspect_source(listing, folder):
    """Vérifie le dépôt public, et rend le Cargo.lock et la licence."""
    commit, path = listing["commit"], listing["path"]
    if git("clone", "--quiet", "--bare", "--filter=blob:none", f"https://github.com/{listing['repository']}", folder) is None:
        raise Refused("le dépôt n'est pas public")
    # GitHub sert aussi les commits des copies d'un dépôt : celui-ci doit être dans une branche de l'auteur.
    if not git("for-each-ref", "--contains", commit, "refs/heads", "refs/tags", folder=folder):
        raise Refused("ce commit n'est dans aucune branche du dépôt")

    def nearest(name, wanted=lambda _: True):
        here = PurePosixPath(path)
        for place in (here, *here.parents):
            text = git("show", f"{commit}:{(place / name).as_posix()}", folder=folder)
            if text is not None and wanted(text):
                return text
        return None

    def section(text, *names):
        value = tomllib.loads(text)
        for name in names:
            value = value.get(name, {}) if isinstance(value, dict) else {}
        return value

    crate = git("show", f"{commit}:{(PurePosixPath(path) / 'Cargo.toml').as_posix()}", folder=folder)
    if crate is None:
        raise Refused(f"pas de Cargo.toml dans {path}")
    try:
        license = section(crate, "package", "license")
        if license == {"workspace": True}:
            workspace = nearest("Cargo.toml", lambda text: "workspace" in tomllib.loads(text))
            license = section(workspace or "", "workspace", "package", "license")
    except tomllib.TOMLDecodeError as error:
        raise Refused(f"Cargo.toml illisible : {error}") from None
    lock = nearest("Cargo.lock")
    if lock is None:
        raise Refused("Cargo.lock doit être dans le dépôt")
    return lock, check_license(license)


def audit(lock):
    """Refuse une dépendance qui a une faille connue."""
    with tempfile.TemporaryDirectory() as folder:
        # Un nom à part : cargo ne lit ainsi aucun réglage de l'auteur.
        file = Path(folder, "Cargo.lock")
        file.write_text(lock)
        done = subprocess.run(["cargo", "audit", "--json", "--file", file], cwd=folder, capture_output=True, text=True, check=False)
    try:
        found = json.loads(done.stdout)["vulnerabilities"]["list"]
    except (ValueError, KeyError):
        raise Refused(f"les failles connues n'ont pas pu être cherchées : {done.stderr[-300:]}") from None
    if found:
        names = sorted({f"{one['package']['name']} ({one['advisory']['id']})" for one in found})
        raise Refused("dépendance avec une faille connue : " + ", ".join(names))


# --- GitHub ---


def api(path, method="GET", missing=False, **fields):
    """Appelle l'API du dépôt du magasin. `missing` : une adresse absente donne None."""
    command = ["gh", "api", "-X", method, f"repos/{os.environ['GITHUB_REPOSITORY']}/{path}"]
    if fields:
        command += ["--input", "-"]
    done = subprocess.run(command, input=json.dumps(fields) if fields else None, capture_output=True, text=True, check=False)
    if done.returncode != 0:
        if missing and "HTTP 404" in done.stderr:
            return None
        raise RuntimeError(f"{method} {path} : {done.stderr.strip()}")
    return json.loads(done.stdout) if done.stdout.strip() else None


def pages(path):
    found, page = [], 1
    while True:
        more = api(f"{path}{'&' if '?' in path else '?'}per_page=100&page={page}")
        found += more
        if len(more) < 100:
            return found
        page += 1


def output(**values):
    with open(os.environ["GITHUB_OUTPUT"], "a") as file:
        file.writelines(f"{name}={value}\n" for name, value in values.items())


def accepted(name):
    """La fiche déjà dans `main`, ou rien."""
    file = ROOT / "extensions" / f"{name}.json"
    return read_listing(file.read_text()) if file.exists() else None


def reviewers():
    return json.loads((ROOT / "reviewers.json").read_text())["reviewers"]


def request(number):
    """La demande : (pull request, sorte, extension, fiche proposée)."""
    pull = api(f"pulls/{int(number)}")
    # Un renommage cache l'ancien nom : il compte comme un second fichier.
    files = []
    for file in pages(f"pulls/{int(number)}/files"):
        files.append((file["filename"], file["status"]))
        if "previous_filename" in file:
            files.append((file["previous_filename"], "removed"))
    kind, name = what_changes(files)
    listing = None
    if kind == "extension":
        content = api(f"contents/extensions/{name}.json?ref={pull['head']['sha']}")
        listing = read_listing(base64.b64decode(content["content"]).decode(errors="replace"))
        base = accepted(name)
        if base and number_of(listing) <= number_of(base):
            raise Refused(f"la version doit dépasser {base['version']}")
    return pull, kind, name, listing


def number_of(listing):
    return number(listing["version"])


def published(folder):
    """Le catalogue publié. Seule une publication absente donne un magasin vide."""
    release = api("releases/tags/catalog", missing=True)
    if release is None:
        return {"extensions": []}
    files = {file["name"] for file in pages(f"releases/{release['id']}/assets")}
    if "catalog.json" not in files:
        return recovered(files, folder)
    subprocess.run(["gh", "release", "download", "catalog", "--pattern", "catalog.json", "--dir", folder], check=True)
    return json.loads(Path(folder, "catalog.json").read_text())


def complete(catalog, files):
    """Chaque programme annoncé par ce catalogue est bien publié."""
    offers = [offer["manifest"] for offer in catalog["extensions"]]
    return all(f"{offer['id']}-{offer['version']}.wasm" in files for offer in offers)


def recovered(files, folder):
    """Le catalogue effacé par une publication interrompue, repris du dernier lancement qui l'avait préparé."""
    runs = api("actions/workflows/publish.yml/runs?branch=main&per_page=20")["workflow_runs"]
    for run in runs:
        if run["event"] not in ("push", "workflow_dispatch"):
            continue
        place = Path(folder, str(run["id"]))
        command = ["gh", "run", "download", str(run["id"]), "--name", "magasin", "--dir", place]
        if subprocess.run(command, capture_output=True, check=False).returncode != 0:
            continue
        catalog = json.loads((place / "catalog.json").read_text())
        if complete(catalog, files):
            print(f"::warning::catalogue absent, repris du lancement {run['id']}")
            return catalog
    raise RuntimeError("le catalogue publié a disparu, et aucun lancement récent ne l'a gardé")


def latest_offer(catalog, name):
    """La version la plus récente du magasin, toutes interfaces confondues."""
    offers = [offer for offer in catalog["extensions"] if offer["manifest"]["id"] == name]
    return max(offers, key=lambda offer: number(offer["manifest"]["version"]), default=None)


def built(program, name, listing):
    """Fait charger le programme par Genkano, et vérifie qu'il est celui de la fiche."""
    with tempfile.TemporaryDirectory() as folder:
        empty = Path(folder, "vide.json")
        empty.touch()
        done = subprocess.run(["publish-extensions", empty, folder, program], capture_output=True, text=True, check=False)
        if done.returncode != 0:
            raise Refused(f"Genkano refuse ce programme : {done.stderr.strip()[-300:]}")
        [offer] = json.loads(Path(folder, "catalog.json").read_text())["extensions"]
    manifest = offer["manifest"]
    if (manifest["id"], manifest["version"]) != (name, listing["version"]):
        raise Refused(f"le programme dit {manifest['id']} {manifest['version']}, la fiche {name} {listing['version']}")
    return offer


def examine(name, listing, program):
    """Tous les contrôles d'une version. Rend son offre et sa licence."""
    with tempfile.TemporaryDirectory() as folder:
        lock, license = inspect_source(listing, folder)
    audit(lock)
    return built(program, name, listing), license


# --- Les commandes des workflows ---


def command_read(pull_number):
    """Ce que la demande veut changer, avant de compiler quoi que ce soit."""
    pull, kind, name, listing = request(pull_number)
    output(kind=kind, id=name or "", head=pull["head"]["sha"], **target(listing))


def target(listing):
    return {field: listing[field] for field in ("repository", "path", "commit")} if listing else {}


def command_judge(pull_number, head, folder):
    """Contrôle la version compilée, et dit si elle est sensible."""
    pull, kind, name, listing = request(pull_number)
    if pull["head"]["sha"] != head:
        raise Refused("la demande a changé pendant les contrôles, qui recommencent")
    lines = []
    if kind == "extension":
        [program] = Path(folder).glob("*.wasm")
        offer, license = examine(name, listing, program)
        permissions = offer["manifest"]["permissions"]
        with tempfile.TemporaryDirectory() as store:
            old = latest_offer(published(store), name)
        before = old["manifest"]["permissions"] if old else None
        reasons = why_sensitive(listing, accepted(name), permissions, before, pull["user"]["login"])
        kind = "sensitive" if reasons else "simple"
        known = set(asked(before or {}))
        rights = [f"- {right_name(*r)}{'' if r in known else ' **(nouveau)**'}" for r in asked(permissions)]
        source = f"https://github.com/{listing['repository']}"
        changes = f"{source}/tree/{listing['commit']}"
        if base := accepted(name):
            if base["repository"] == listing["repository"]:
                changes = f"{source}/compare/{base['commit']}...{listing['commit']}"
        lines = [
            f"**{name} {listing['version']}** compile, se charge dans Genkano et n'a pas de faille connue. Licence : {license}.",
            "",
            "Elle attend deux relecteurs :" if reasons else "Rien de sensible : elle sort sans attendre personne.",
            *(f"- {reason}" for reason in reasons),
            "",
            "Permissions :" if rights else "Aucune permission.",
            *rights,
            "",
            f"[Lire le code]({changes})",
        ]
    elif kind == "withdrawal":
        lines = [f"Retrait de **{name}**. Un relecteur suffit."]
    else:
        lines = ["Changement des règles ou des outils du magasin. Deux relecteurs doivent l'accepter."]
    comment(pull_number, "\n".join(lines))
    status(head, CHECKS, "success", kind)


def comment(pull_number, text):
    text = f"{MARK}\n{text}"
    for old in pages(f"issues/{int(pull_number)}/comments"):
        if old["user"]["login"] == BOT and old["body"].startswith(MARK):
            api(f"issues/comments/{old['id']}", "PATCH", body=text)
            return
    api(f"issues/{int(pull_number)}/comments", "POST", body=text)


def status(head, context, state, description):
    api(f"statuses/{head}", "POST", context=context, state=state, description=description)


def command_decide():
    """Compte les accords de chaque demande ouverte, et fusionne celles qui les ont.

    Ainsi, relire ne demande aucun droit d'écrire dans ce dépôt. Un changement
    des règles reste fusionné à la main, par un administrateur.
    """
    merged = False
    for pull in pages("pulls?state=open&base=main"):
        merged |= decide(pull)
    if merged:
        # Une fusion faite par un workflow n'en lance pas d'autre.
        api("actions/workflows/publish.yml/dispatches", "POST", ref="main")


def decide(pull):
    head, author = pull["head"]["sha"], pull["user"]["login"]
    checks = [s for s in pages(f"commits/{head}/statuses") if s["context"] == CHECKS and s["creator"]["login"] == BOT]
    if not checks or checks[0]["state"] != "success":
        return False
    kind = checks[0]["description"]
    try:
        _, _, name, listing = request(pull["number"])
    except Refused:
        return False
    base = accepted(name) if name else None
    maintainers = [person for known in (base, listing) if known for person in known["maintainers"]]
    agreed, refused = approvals(pages(f"pulls/{pull['number']}/reviews"), reviewers(), [author, *maintainers], head)
    wanted = needed(kind, author, reviewers(), base["maintainers"] if base else [])
    ready = len(agreed) >= wanted and not refused
    said = f"{len(agreed)} accord(s) sur {wanted}" + (f", refus de {', '.join(sorted(refused))}" if refused else "")
    status(head, REVIEW, "success" if ready else "pending", said[:140])
    print(f"#{pull['number']} {kind} : {said}")
    if not ready or kind not in ("simple", "sensitive", "withdrawal") or pull["draft"]:
        return False
    api(f"pulls/{pull['number']}/merge", "PUT", sha=head, merge_method="squash")
    return True


def command_next():
    """La prochaine extension à publier : une seule par lancement, pour que deux auteurs ne se croisent jamais."""
    with tempfile.TemporaryDirectory() as folder:
        catalog = published(folder)
    for file in sorted((ROOT / "extensions").glob("*.json")):
        listing = read_listing(file.read_text())
        offer = latest_offer(catalog, file.stem)
        if offer is None or number(offer["manifest"]["version"]) < number_of(listing):
            output(id=file.stem, **target(listing))
            return
    output(id="")


def command_publish(name, folder, out):
    """Prépare dans `out` le catalogue et le programme à publier. `name` vide : seulement les retraits."""
    out = Path(out)
    out.mkdir()
    with tempfile.TemporaryDirectory() as store:
        catalog = published(store)
    withdraw(catalog, {file.stem for file in (ROOT / "extensions").glob("*.json")})
    if name:
        listing = accepted(name)
        [program] = Path(folder).glob("*.wasm")
        examine(name, listing, program)
        old = Path(out, "catalog.json")
        old.write_text(json.dumps(catalog))
        subprocess.run(["publish-extensions", old, out, program], check=True)
        # Genkano ne garde que les offres : le reste est à nous.
        catalog["extensions"] = json.loads(old.read_text())["extensions"]
        offer = latest_offer(catalog, name)
        offer["badge"] = badge(listing, agreed_for(name, listing))
        record(catalog, name, offer)
    Path(out, "catalog.json").write_text(json.dumps(catalog, indent=2, ensure_ascii=False) + "\n")


def agreed_for(name, listing):
    """Les relecteurs qui ont accepté la version de cette fiche."""
    commit = git("log", "-1", "--format=%H", "--", f"extensions/{name}.json", folder=ROOT).strip()
    for pull in pages(f"commits/{commit}/pulls"):
        if pull["merged_at"]:
            excluded = [pull["user"]["login"], *listing["maintainers"]]
            return approvals(pages(f"pulls/{pull['number']}/reviews"), reviewers(), excluded, pull["head"]["sha"])[0]
    return set()


def main():
    command, *arguments = sys.argv[1:]
    commands = {
        "read": command_read,
        "judge": command_judge,
        "decide": command_decide,
        "next": command_next,
        "publish": command_publish,
    }
    try:
        commands[command](*arguments)
    except Refused as refused:
        print(f"::error::{refused}")
        if command in ("read", "judge"):
            comment(arguments[0], f"Refusé : {refused}")
        sys.exit(1)


if __name__ == "__main__":
    main()
