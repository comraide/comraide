import os
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "deploy.sh"


def install_mock_commands(
    tmp_path: Path, running_services: str = "", compose_version: str = "2.24.5"
) -> tuple[Path, Path]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    docker_log = tmp_path / "docker.log"
    running_file = tmp_path / "running-services"
    running_file.write_text(running_services)

    docker = bin_dir / "docker"
    docker.write_text(
        f"""#!/usr/bin/env bash
line="$* | DATABASE_URL=${{DATABASE_URL-}} POSTGRES_PASSWORD=${{POSTGRES_PASSWORD-}}"
printf '%s\n' "$line" >> "$DOCKER_MOCK_LOG"
if [[ $* == 'compose version' ]]; then
    echo 'Docker Compose version test'
elif [[ $* == 'compose version --short' ]]; then
    echo '{compose_version}'
elif [[ $* == 'compose --profile tls ps --status running --services' ]]; then
    cat "$DOCKER_MOCK_PS" 2>/dev/null || true
elif [[ $* == 'compose --profile tls ps' ]]; then
    echo 'mock services'
fi
exit 0
"""
    )
    docker.chmod(0o755)

    curl = bin_dir / "curl"
    curl.write_text(
        """#!/usr/bin/env bash
output=
while (($#)); do
    if [[ $1 == '-o' ]]; then
        output=$2
        shift 2
    else
        shift
    fi
done
cp "$TEST_COMPOSE_SOURCE" "$output"
"""
    )
    curl.chmod(0o755)
    return docker_log, running_file


def run_deploy(
    tmp_path: Path,
    input_text: str,
    running_services: str = "",
    compose_version: str = "2.24.5",
    args: tuple[str, ...] = (),
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    docker_log, running_file = install_mock_commands(tmp_path, running_services, compose_version)
    env = os.environ.copy()
    env.update(
        {
            "APP_IMAGE": "example/app:test",
            "COMRAIDE_DEPLOY_FORCE_STDIN": "1",
            "DATABASE_URL": "postgresql+psycopg://leak:leak@shell-leak:5432/leak",
            "POSTGRES_PASSWORD": "shellleakpassword123",
            "DOCKER_MOCK_LOG": str(docker_log),
            "DOCKER_MOCK_PS": str(running_file),
            "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}",
            "TEST_COMPOSE_SOURCE": str(ROOT / "compose.yaml"),
        }
    )
    result = subprocess.run(
        [str(SCRIPT), *args],
        cwd=tmp_path,
        env=env,
        input=input_text,
        capture_output=True,
        text=True,
        check=False,
    )
    commands = docker_log.read_text().splitlines() if docker_log.exists() else []
    return result, commands


EMPTY_SHELL_VARS = " | DATABASE_URL= POSTGRES_PASSWORD="


def new_env_input(compose_database: bool = True) -> str:
    answers = ["secret-token", "oidc-client-secret", ""]
    if compose_database:
        answers.append("")
    answers.extend(
        [
            "",
            "",
            "model-key",
            "model-name",
            "",
            "comraide.example.com",
            "app.example.com",
            "ops@example.com",
            "",
        ]
    )
    return "\n".join(answers)


def existing_env() -> str:
    return """TELEGRAM_BOT_TOKEN="token"
TELEGRAM_OIDC_CLIENT_SECRET="test-oidc-secret"
DATABASE_URL="postgresql+psycopg://user:pass@external.example.com:5432/comraide"
POSTGRES_PASSWORD="notusednotused"
TIMEZONE="UTC"
OPENAI_BASE_URL="https://api.openai.com/v1"
OPENAI_API_KEY="key"
OPENAI_MODEL="model"
WEB_SESSION_SECRET="secret"
WEB_COOKIE_SECURE=true
ADMIN_WEB_DOMAIN="comraide.example.com"
USER_WEB_DOMAIN="app.example.com"
TRAEFIK_ACME_EMAIL="ops@example.com"
COMPOSE_PROFILES=tls
"""


def existing_compose_env() -> str:
    return """TELEGRAM_BOT_TOKEN="token"
TELEGRAM_OIDC_CLIENT_SECRET="test-oidc-secret"
POSTGRES_PASSWORD="notusednotused"
TIMEZONE="UTC"
OPENAI_BASE_URL="https://api.openai.com/v1"
OPENAI_API_KEY="key"
OPENAI_MODEL="model"
WEB_SESSION_SECRET="secret"
WEB_COOKIE_SECURE=true
ADMIN_WEB_DOMAIN="comraide.example.com"
USER_WEB_DOMAIN="app.example.com"
TRAEFIK_ACME_EMAIL="ops@example.com"
COMPOSE_PROFILES=compose-db,tls
"""


def test_deploy_replaces_stale_compose_file(tmp_path: Path) -> None:
    stale = tmp_path / "compose.yaml"
    stale.write_text("stale: true\n")

    result, _commands = run_deploy(tmp_path, "\n" + new_env_input())

    assert result.returncode == 0, result.stderr
    assert stale.read_text() == (ROOT / "compose.yaml").read_text()
    assert (tmp_path / "compose.yaml.backup").read_text() == "stale: true\n"


def test_deploy_downloads_compose_creates_env_and_starts_fresh_stack(tmp_path: Path) -> None:
    result, commands = run_deploy(tmp_path, "\n" + new_env_input())

    assert result.returncode == 0, result.stderr
    assert (tmp_path / "compose.yaml").exists()
    env_text = (tmp_path / ".env").read_text()
    assert 'TELEGRAM_BOT_TOKEN="secret-token"' in env_text
    assert 'TELEGRAM_OIDC_CLIENT_SECRET="oidc-client-secret"' in env_text
    assert 'WEB_COOKIE_SECURE=true' in env_text
    assert 'ADMIN_WEB_DOMAIN="comraide.example.com"' in env_text
    assert 'USER_WEB_DOMAIN="app.example.com"' in env_text
    assert 'COMPOSE_PROFILES=compose-db,tls' in env_text
    assert "DATABASE_URL" not in env_text

    password_match = re.search(r'^POSTGRES_PASSWORD="([0-9a-f]{40})"$', env_text, re.MULTILINE)
    assert password_match is not None

    compose_prefix = "compose --profile tls --profile compose-db"
    assert "pull example/app:test" + EMPTY_SHELL_VARS in commands
    assert f"{compose_prefix} run --rm migrate" + EMPTY_SHELL_VARS in commands
    up_command = f"{compose_prefix} up --detach --no-build --no-deps bot web userweb"
    assert up_command + EMPTY_SHELL_VARS in commands
    assert f"{compose_prefix} up --detach --no-build traefik" + EMPTY_SHELL_VARS in commands
    assert not any("--force-recreate" in command for command in commands)


def test_deploy_external_database_restarts_running_application(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text(existing_env())

    result, commands = run_deploy(tmp_path, "u\n", running_services="bot\nweb\n")

    assert result.returncode == 0, result.stderr
    assert "Running application containers detected" in result.stdout
    assert "Start PostgreSQL" not in result.stderr
    compose_prefix = "compose --profile tls"
    migrate_command = f"{compose_prefix} run --rm --no-deps migrate" + EMPTY_SHELL_VARS
    up_flags = "up --detach --no-build --no-deps --force-recreate"
    restart_command = f"{compose_prefix} {up_flags} bot web userweb" + EMPTY_SHELL_VARS
    assert migrate_command in commands
    assert restart_command in commands
    assert not any(command.startswith("compose --profile tls pull db") for command in commands)


def test_deploy_existing_compose_env_does_not_ask_database_question(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text(existing_compose_env())

    result, commands = run_deploy(tmp_path, "u\n")

    assert result.returncode == 0, result.stderr
    assert "Start PostgreSQL" not in result.stderr
    compose_prefix = "compose --profile tls --profile compose-db"
    assert f"{compose_prefix} run --rm migrate" + EMPTY_SHELL_VARS in commands
    assert not any("--no-deps migrate" in command for command in commands)
    assert any(command.startswith(f"{compose_prefix} pull db") for command in commands)


def test_deploy_overwrites_env_after_confirmation(tmp_path: Path) -> None:
    original = "TELEGRAM_BOT_TOKEN=old\n"
    (tmp_path / ".env").write_text(original)

    database_url = "postgresql+psycopg://user:pass@external.example.com:5432/comraide"
    input_text = f"o\nn\n{database_url}\n" + new_env_input(compose_database=False)
    result, _commands = run_deploy(tmp_path, input_text)

    assert result.returncode == 0, result.stderr
    assert "Start PostgreSQL" in result.stderr
    backups = list(tmp_path.glob(".env.backup.*"))
    assert len(backups) == 1
    assert backups[0].read_text() == original
    env_text = (tmp_path / ".env").read_text()
    assert 'TELEGRAM_BOT_TOKEN="secret-token"' in env_text
    assert 'TELEGRAM_OIDC_CLIENT_SECRET="oidc-client-secret"' in env_text
    assert f'DATABASE_URL="{database_url}"' in env_text
    assert "\nCOMPOSE_PROFILES=tls\n" in env_text
    assert "Wrote a new .env; previous copy is" in result.stdout


def test_deploy_rejects_insecure_cookie_setting_in_existing_env(tmp_path: Path) -> None:
    insecure = existing_env().replace("WEB_COOKIE_SECURE=true", "WEB_COOKIE_SECURE=false")
    (tmp_path / ".env").write_text(insecure)

    result, commands = run_deploy(tmp_path, "u\n")

    assert result.returncode == 1
    assert "WEB_COOKIE_SECURE=true is required" in result.stderr
    assert not any(command.startswith("pull ") for command in commands)


def test_deploy_rejects_outdated_compose_version(tmp_path: Path) -> None:
    result, commands = run_deploy(tmp_path, "\n", compose_version="2.19.1")

    assert result.returncode == 1
    assert "Docker Compose v2.20.2 or newer is required, found v2.19.1" in result.stderr
    assert not any(command.startswith("pull ") for command in commands)
def test_deploy_yes_uses_existing_env_without_asking(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text(existing_env())

    # no input at all: if the question were still asked, the read would hit
    # the end of input and the script would fail
    result, commands = run_deploy(tmp_path, "", running_services="bot\nweb\n", args=("-y",))

    assert result.returncode == 0, result.stderr
    assert "Use it or overwrite" not in result.stdout
    assert "Using existing .env." in result.stdout
    assert "Start PostgreSQL" not in result.stderr
    migrate_command = "compose --profile tls run --rm --no-deps migrate" + EMPTY_SHELL_VARS
    assert migrate_command in commands


def test_deploy_yes_long_form_also_skips_the_question(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text(existing_compose_env())

    result, _commands = run_deploy(tmp_path, "", args=("--yes",))

    assert result.returncode == 0, result.stderr
    assert "Use it or overwrite" not in result.stdout
    assert "Using existing .env." in result.stdout


def test_deploy_yes_without_env_warns_and_creates_interactively(tmp_path: Path) -> None:
    result, _commands = run_deploy(tmp_path, "\n" + new_env_input(), args=("--yes",))

    assert result.returncode == 0, result.stderr
    assert "Warning: --yes was passed but no .env file exists" in result.stderr
    env_text = (tmp_path / ".env").read_text()
    assert 'TELEGRAM_BOT_TOKEN="secret-token"' in env_text


def test_deploy_rejects_unknown_argument(tmp_path: Path) -> None:
    result, _commands = run_deploy(tmp_path, "", args=("--bogus",))

    assert result.returncode == 1
    assert "unknown argument: --bogus" in result.stderr
