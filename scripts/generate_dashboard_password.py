"""Print an env entry for PLATFORM_DASHBOARD_PASSWORDS."""
import secrets
import string
import sys


def main():
    label = (sys.argv[1] if len(sys.argv) > 1 else "shared").strip()
    if not label or any(ch in label for ch in "=,"):
        raise SystemExit("Метка не должна быть пустой и содержать '=' или ','.")
    alphabet = string.ascii_letters + string.digits + "-_"
    password = "".join(secrets.choice(alphabet) for _ in range(24))
    print(f"{label}={password}")


if __name__ == "__main__":
    main()
