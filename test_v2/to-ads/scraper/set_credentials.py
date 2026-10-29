r"""
set_credentials.py — store the grants.vermont.gov login for this machine.

Run once per machine. The username and password go into the Windows Credential
Manager under the service name "grants.vermont.gov", which is where
master_scrape_v2.py reads them from.

Nothing is written to disk inside this folder. The shared folder never contains
a password, so it stays safe to copy or hand to someone else.

    py scraper\set_credentials.py          store / replace the credentials
    py scraper\set_credentials.py --check  report whether they are already set
"""

import getpass
import sys

import keyring

SERVICE = "grants.vermont.gov"


def check() -> bool:
    user = keyring.get_password(SERVICE, "username")
    pwd = keyring.get_password(SERVICE, "password")
    if user and pwd:
        print(f"  OK   credentials found for '{user}'")
        return True
    print("  --   no credentials stored on this machine")
    return False


def store() -> None:
    print(f"\nStoring the grants.vermont.gov login in the Windows Credential Manager.")
    print("Nothing is saved into this folder.\n")
    user = input("  Username: ").strip()
    if not user:
        sys.exit("Aborted — no username entered.")
    pwd = getpass.getpass("  Password (not shown): ")
    if not pwd:
        sys.exit("Aborted — no password entered.")

    keyring.set_password(SERVICE, "username", user)
    keyring.set_password(SERVICE, "password", pwd)

    # Read it straight back. A silent keyring backend failure would otherwise only
    # surface in the middle of a scrape run, after the browser had already opened.
    if keyring.get_password(SERVICE, "username") != user or \
       keyring.get_password(SERVICE, "password") != pwd:
        sys.exit("Stored, but could not be read back — the keyring backend is not working.")

    print(f"\n  OK   stored for '{user}'. You can now run 3-UPDATE-DATA.bat.")


if __name__ == "__main__":
    if "--check" in sys.argv:
        sys.exit(0 if check() else 1)
    store()
