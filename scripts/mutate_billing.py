import os
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

MODEL = Path("domprozrachno/modules/billing/domain/models.py")
MUTATIONS = (
    ("нижняя граница", "MIN_CHARGE_MINOR <=", "MIN_CHARGE_MINOR <"),
    ("верхняя граница", "<= MAX_CHARGE_MINOR", "< MAX_CHARGE_MINOR"),
    ("нулевая строка", "amount_minor <= 0", "amount_minor < 0"),
    ("несовпавший итог", "!= sum(", "== sum("),
    ("повторная публикация", "if self.published_at is not None:", "if False:"),
    (
        "булевы копейки",
        "type(self.amount_minor) is not int",
        "not isinstance(self.amount_minor, int)",
    ),
    ("месяц 00", "0[1-9]|1[0-2]", "0[0-9]|1[0-2]"),
)


def execute(directory: Path) -> int:
    env = {**os.environ, "PYTHONPATH": str(directory), "PYTHONDONTWRITEBYTECODE": "1"}
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "tests/unit/test_acceptance_cases.py"],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        check=False,
    ).returncode


def main() -> None:
    with TemporaryDirectory(prefix="domprozrachno-mutation-") as temporary:
        directory = Path(temporary)
        shutil.copytree(
            "src/domprozrachno",
            directory / "domprozrachno",
            ignore=shutil.ignore_patterns("__pycache__"),
        )
        source = directory / MODEL
        original = source.read_text(encoding="utf-8")
        if execute(directory) != 0:
            raise SystemExit("Исходный прогон должен пройти.")
        detected = 0
        for name, old, new in MUTATIONS:
            if original.count(old) != 1:
                raise SystemExit(f"Не найдено единственное место для мутации: {name}")
            source.write_text(original.replace(old, new, 1), encoding="utf-8")
            result = execute(directory)
            if result not in (0, 1):
                raise SystemExit(f"Прогон не завершился штатно: {name}, код {result}.")
            detected += result == 1
            print(f"{name} — {'обнаружено' if result == 1 else 'выжило'}")
        ratio = detected / len(MUTATIONS)
        print(f"Мутационный балл: {detected}/{len(MUTATIONS)} ({ratio:.0%})")
        sys.exit(0 if ratio >= 0.7 else 1)


if __name__ == "__main__":
    main()
