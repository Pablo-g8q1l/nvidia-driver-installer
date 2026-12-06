# -*- coding: utf-8 -*-
"""Interface translations (Polish / English).

Convention: the translation key is the original Polish text. For Polish, tr()
returns the text unchanged; for English it looks it up in the _EN dictionary
(no entry → Polish text as a fallback, the program still works).
"""
from __future__ import annotations

_current_language = "pl"


def set_language(lang: str) -> None:
    """Sets the interface language: "pl" or "en"."""
    global _current_language
    _current_language = lang if lang in ("pl", "en") else "pl"


def get_language() -> str:
    """Returns the current interface language."""
    return _current_language


def tr(text: str) -> str:
    """Translates interface text into the current language."""
    if _current_language == "pl":
        return text
    return _EN.get(text, text)


def tr_prefix(text: str) -> str:
    """tr() tolerant of a dynamic suffix in parentheses.

    Used for installation step and error messages whose text ends with a
    runtime value in parentheses (e.g. a package name) that is not in the
    dictionary. Then only the prefix before " (" is translated.
    """
    t = tr(text)
    if t == text and text.endswith(")") and " (" in text:
        prefix, _, rest = text.rpartition(" (")
        return tr(prefix) + f" ({rest}"
    return t


# Translation dictionary: Polish text → English
_EN = {
    "Secure Boot wyłączony, klucz DKMS zgłoszony, ale moduł nvidia nie jest"
    " podpisany — zanim włączysz Secure Boot, zainstaluj sterownik ponownie.":
        "Secure Boot is off and the DKMS key is enrolled, but the nvidia module"
        " is not signed — reinstall the driver before turning Secure Boot on.",
    "Sterownik NVIDIA nie jest zainstalowany — blokada nouveau została zdjęta,"
    " system uruchomi się na sterowniku nouveau.":
        "The NVIDIA driver is not installed — the nouveau blacklist was removed,"
        " the system will start on the nouveau driver.",
    "Możesz spróbować ponownie albo wybrać inną metodę.":
        "You can try again or pick another method.",
    # --- Main window / tabs ---
    "Instalacja": "Installation",
    "Monitor GPU": "GPU Monitor",
    "Diagnostyka": "Diagnostics",
    "Historia": "History",
    "Ustawienia": "Settings",
    "Wykrywanie systemu...": "Detecting system...",
    "brak karty NVIDIA": "no NVIDIA card",

    # --- Installation page ---
    "Wykryty system": "Detected system",
    "Dystrybucja: wykrywanie...": "Distribution: detecting...",
    "Karta graficzna: wykrywanie...": "Graphics card: detecting...",
    "Obecny sterownik: wykrywanie...": "Current driver: detecting...",
    "Dystrybucja": "Distribution",
    "Karta graficzna": "Graphics card",
    "Obecny sterownik": "Current driver",
    "Uruchomione jądro": "Running kernel",
    "(nieobsługiwana — instalacja zablokowana)":
        "(unsupported — installation blocked)",
    "nie wykryto karty NVIDIA": "no NVIDIA card detected",
    "Tryb podglądu — instalacja dostępna tylko na Linuksie.":
        "Preview mode — installation is only available on Linux.",
    "Metoda instalacji": "Installation method",
    "Repozytorium dystrybucji (zalecane)": "Distribution repository (recommended)",
    "Plik .run z serwerów NVIDIA": ".run file from NVIDIA servers",
    "NVK — sterownik open source (Mesa)": "NVK — open source driver (Mesa)",
    "Sprawdzanie dostępnej wersji...": "Checking available version...",
    "Pobieranie listy wersji...": "Fetching version list...",
    "Bez komponentów NVIDIA, pełne wsparcie Wayland. Najlepiej działa"
    " na kartach RTX 20xx i nowszych.":
        "No NVIDIA components, full Wayland support. Works best on"
        " RTX 20xx cards and newer.",
    "Otwarte moduły jądra (open kernel modules) — RTX 20xx i nowsze":
        "Open kernel modules — RTX 20xx and newer",
    "Utwórz migawkę systemu Timeshift przed instalacją":
        "Create a Timeshift system snapshot before installation",
    "Przed instalacją zostanie utworzona migawka systemu (Timeshift).":
        "A system snapshot (Timeshift) will be created before the installation.",
    "Dostępna nowsza wersja sterownika:": "A newer driver version is available:",
    "zainstalowana:": "installed:",
    "ZAINSTALUJ STEROWNIK": "INSTALL DRIVER",
    "Tutaj pojawi się szczegółowy przebieg instalacji...":
        "Detailed installation progress will appear here...",
    "Production (stabilna)": "Production (stable)",
    "New Feature": "New Feature",
    "Beta": "Beta",
    "Legacy": "Legacy",
    "(brak internetu — wersje zapasowe)": "(no internet — fallback versions)",
    "lista z": "list from",
    "brak połączenia": "no connection",
    "najnowsza": "newest",
    "Dostępne wersje:": "Available versions:",
    "(zalecany)": "(recommended)",
    "Wykryta wersja:": "Detected version:",
    "Nie udało się wykryć wersji w repozytorium.":
        "Could not detect the repository version.",
    "NVK jest w całości open source.": "NVK is fully open source.",
    "Karty RTX 50xx i nowsze działają wyłącznie z otwartymi"
    " modułami jądra — wybór jest wymuszony.":
        "RTX 50xx and newer cards work only with open kernel"
        " modules — the choice is enforced.",
    "Otwarte moduły wymagają karty RTX 20xx lub nowszej.":
        "Open modules require an RTX 20xx card or newer.",
    "Repozytorium Debiana nie oferuje wariantu open — wybierz"
    " źródło Repozytorium NVIDIA albo metodę .run.":
        "The Debian repository has no open variant — choose the NVIDIA"
        " repository source or the .run method.",
    "Repozytorium NVIDIA dla Debiana instaluje wyłącznie otwarte"
    " moduły — zamknięte daje Repozytorium Debiana albo metoda .run.":
        "The NVIDIA repository for Debian installs open modules only —"
        " for closed ones use the Debian repository or the .run method.",
    "Repozytorium NVIDIA dla Debiana ma tylko sterowniki"
    " 590 i nowsze, które nie obsługują już Twojej karty"
    " — użyj Repozytorium Debiana albo metody .run"
    " z zalecaną wersją.":
        "The NVIDIA repository for Debian carries only drivers 590 and newer,"
        " which no longer support your card — use the Debian repository or"
        " the .run method with the recommended version.",
    'Klucz zgłoszony — potwierdź go przy najbliższym uruchomieniu komputera (niebieski ekran MokManager).':
        'Key enrolled — confirm it at the next boot (blue MokManager screen).',
    'Secure Boot jest włączony':
        'Secure Boot is enabled',
    'Na tej dystrybucji program nie zgłasza jeszcze klucza modułu do Secure Boot. Moduł nvidia może nie zostać załadowany po restarcie (obraz na procesorze albo czarny ekran). Wyłączenie Secure Boot w UEFI cofa ten problem.':
        'On this distribution the program does not enroll the module key for Secure Boot yet. The nvidia module may be rejected after a restart (CPU rendering or a black screen). Disabling Secure Boot in UEFI undoes the problem.',
    'Jądro tego systemu nie wymaga podpisanych modułów (Secure Boot pilnuje tu tylko startu systemu), więc sterownik załaduje się normalnie. Nie trzeba zgłaszać żadnego klucza.':
        'This system\'s kernel does not require signed modules (Secure Boot only guards the boot here), so the driver will load normally. No key has to be enrolled.',
    'Secure Boot włączony, ale jądro nie wymaga podpisanych modułów — sterownik nvidia ładuje się bez klucza':
        'Secure Boot enabled, but the kernel does not require signed modules — the nvidia driver loads without a key',
    'Biblioteki 32-bit':
        '32-bit libraries',
    'W systemie nie jest włączona architektura i386, więc sterownik nie zainstaluje swoich bibliotek 32-bit. Bez nich gry 32-bit (część gier w Steamie, Wine, Proton) nie skorzystają z karty NVIDIA.\n\nWłączyć architekturę i386 i zainstalować biblioteki 32-bit?':
        'The i386 architecture is not enabled, so the driver will not install its 32-bit libraries. Without them 32-bit games (some Steam games, Wine, Proton) will not use the NVIDIA card.\n\nEnable the i386 architecture and install the 32-bit libraries?',
    'Z bibliotekami 32-bit (architektura i386).':
        'With 32-bit libraries (i386 architecture).',
    'Zainstalowane (gry 32-bit, Steam)':
        'Installed (32-bit games, Steam)',
    'Brak — gry 32-bit (Steam, Wine) nie użyją karty NVIDIA.':
        'Missing — 32-bit games (Steam, Wine) will not use the NVIDIA card.',
    'Wersja {v32}, a działa sterownik {v} — pozostałość po poprzednim. Zainstaluj ponownie sterownik.':
        'Version {v32} while driver {v} is running — left over from the previous one. Reinstall the driver.',
    'Napraw: ponowna instalacja .run albo pakiet :i386 sterownika.':
        'Fix: reinstall the .run driver or install the driver\'s :i386 package.',
    'Napraw: lib32-nvidia-utils (multilib).':
        'Fix: lib32-nvidia-utils (multilib).',
    'Napraw: xorg-x11-drv-nvidia-libs.i686.':
        'Fix: xorg-x11-drv-nvidia-libs.i686.',
    'Napraw: nvidia-gl-G0X-32bit.':
        'Fix: nvidia-gl-G0X-32bit.',
    'Kontynuować mimo to?':
        'Continue anyway?',
    'Sterownik zostanie zainstalowany z gotowymi modułami jądra podpisanymi przez Canonical — tak, jak zaleca Ubuntu przy Secure Boot. Nie trzeba zgłaszać żadnego klucza ani wpisywać hasła po restarcie. Moduł zbudowany przez DKMS (jeśli jest) zostanie usunięty.':
        'The driver will be installed with prebuilt kernel modules signed by Canonical — the way Ubuntu recommends with Secure Boot. No key has to be enrolled and no password typed after the restart. A module built by DKMS (if any) will be removed.',
    'Secure Boot włączony, moduł nvidia podpisany przez Canonical':
        'Secure Boot enabled, nvidia module signed by Canonical',
    'Secure Boot włączony, moduł nvidia podpisany ({s})':
        'Secure Boot enabled, nvidia module signed ({s})',
    'Niepotrzebne — moduł nvidia z gotowego pakietu, bez DKMS':
        'Not needed — prebuilt nvidia module from a package, no DKMS',
    'Aktywna (linia poleceń jądra: {p})':
        'Active (kernel command line: {p})',
    'Instalacja sterownika z modułami podpisanymi przez Canonical':
        'Installing the driver with modules signed by Canonical',
    'Brak modułów podpisanych przez Canonical dla tego jądra — wyłącz Secure Boot albo użyj jądra Ubuntu':
        'No Canonical-signed modules for this kernel — disable Secure Boot or use an Ubuntu kernel',
    'Ta seria nie ma modułów podpisanych przez Canonical — przy Secure Boot wybierz inną albo wyłącz Secure Boot':
        'This series has no Canonical-signed modules — with Secure Boot on, pick another one or disable Secure Boot',
    'podpisane mają:':
        'signed modules in:',
    '(bez podpisu Canonical)':
        '(not signed by Canonical)',
    'Secure Boot jest włączony, a dla tej serii nie ma modułów jądra podpisanych przez Canonical — wybierz inną albo wyłącz Secure Boot.':
        'Secure Boot is on and this series has no kernel modules signed by Canonical — pick another one or disable Secure Boot.',
    'Moduł nvidia nie pochodzi z pakietu podpisanego przez Canonical':
        'The nvidia module does not come from the Canonical-signed package',
    'Jądro załadowałoby moduł nvidia z innego pakietu niż instalowany — sterownik nie działałby po restarcie':
        'The kernel would load an nvidia module from a different package than the one being installed — the driver would not work after the restart',
    'Klucz sterownika czeka na potwierdzenie. Po restarcie, zanim uruchomi się system, pojawi się niebieski ekran MokManager (ma limit czasu — nie odchodź od komputera):\n\n1. Naciśnij dowolny klawisz.\n2. Wybierz „Enroll MOK”.\n3. Wybierz „Continue”.\n4. Wybierz „Yes”.\n5. Wpisz hasło ustalone wcześniej w programie (znaki się nie wyświetlają).\n6. Wybierz „Reboot”.':
        'The driver key is waiting for confirmation. After the restart, before the system starts, a blue MokManager screen appears (it times out — stay at the computer):\n\n1. Press any key.\n2. Choose "Enroll MOK".\n3. Choose "Continue".\n4. Choose "Yes".\n5. Type the password set earlier in the program (characters are not shown).\n6. Choose "Reboot".',
    'Jeśli ten ekran minie, klucz nie zostanie zaufany i moduł nvidia się nie załaduje — zobaczysz czarny ekran albo pulpit bez przyspieszenia grafiki. Wtedy wyłącz Secure Boot w UEFI, uruchom system, zgłoś klucz ponownie w Diagnostyce i po potwierdzeniu włącz Secure Boot.':
        'If this screen times out, the key will not be trusted and the nvidia module will not load — you will see a black screen or a desktop without graphics acceleration. Then disable Secure Boot in UEFI, boot the system, enroll the key again in Diagnostics and turn Secure Boot back on once it is confirmed.',
    'Jeśli ten ekran minie, nic się nie zepsuje — Secure Boot jest wyłączony, więc sterownik działa. Klucz trzeba wtedy zgłosić ponownie w Diagnostyce.':
        'If this screen times out, nothing breaks — Secure Boot is disabled, so the driver works. The key then has to be enrolled again in Diagnostics.',
    'Secure Boot włączony, sterownik nouveau (NVK) — moduł z jądra, podpisany razem z nim':
        'Secure Boot enabled, nouveau driver (NVK) — the module ships with the kernel and is signed with it',
    'Secure Boot włączony, sterownik NVIDIA nie jest zainstalowany':
        'Secure Boot enabled, the NVIDIA driver is not installed',
    'Kontrola wolnego miejsca na /boot':
        'Checking free space on /boot',
    'Za mało miejsca na /boot — nic nie zostało zmienione. Usuń stare jądra albo obrazy ratunkowe (rescue) i spróbuj ponownie':
        'Not enough space on /boot — nothing has been changed. Remove old kernels or rescue images and try again',
    'Secure Boot wyłączony. Klucz DKMS nie jest zgłoszony — zanim włączysz Secure Boot, zgłoś go przyciskiem „Zgłoś klucz DKMS…”, inaczej sterownik się nie załaduje.':
        'Secure Boot disabled. The DKMS key is not enrolled — before enabling Secure Boot, enroll it with the "Enroll DKMS key…" button, otherwise the driver will not load.',
    'Secure Boot wyłączony. Klucz DKMS czeka na potwierdzenie na ekranie MokManager przy najbliższym restarcie.':
        'Secure Boot disabled. The DKMS key is waiting for confirmation on the MokManager screen at the next restart.',
    'Secure Boot wyłączony, klucz DKMS zgłoszony — można włączyć Secure Boot w UEFI':
        'Secure Boot disabled, DKMS key enrolled — Secure Boot can be enabled in UEFI',
    'Zgłoś klucz DKMS (Secure Boot)...':
        'Enroll DKMS key (Secure Boot)...',
    'Sterownik jest podpisany kluczem DKMS, ale firmware jeszcze go nie zna. Program zgłosi ten klucz do zaufanych (MOK) — tak, jak opisuje wiki Debiana. Zrób to, ZANIM włączysz Secure Boot w UEFI; inaczej sterownik się nie załaduje.\n\nUstal teraz hasło jednorazowe (min. 8 znaków, tylko litery i cyfry). Po restarcie pojawi się niebieski ekran MokManager — tam wpiszesz to hasło jeden raz, żeby potwierdzić klucz. Zapisz je sobie: MokManager ma układ klawiatury US.':
        'The driver is signed with the DKMS key, but the firmware does not know it yet. The program will enroll this key as trusted (MOK) — the way the Debian wiki describes. Do it BEFORE enabling Secure Boot in UEFI; otherwise the driver will not load.\n\nChoose a one-time password now (at least 8 characters, letters and digits only). After the restart a blue MokManager screen appears — type this password there once to confirm the key. Write it down: MokManager uses the US keyboard layout.',
    'W systemie nie ma pkexec — podaj hasło administratora (sudo), aby zgłosić klucz:':
        'pkexec is not available — enter the administrator (sudo) password to enroll the key:',
    'Zgłaszanie klucza DKMS...':
        'Enrolling the DKMS key...',
    'Zgłoszenie klucza nie powiodło się.':
        'Key enrollment failed.',
    'Klucz DKMS jest już zgłoszony albo czeka na potwierdzenie.':
        'The DKMS key is already enrolled or waiting for confirmation.',
    'Dopiero po potwierdzeniu klucza włącz Secure Boot w UEFI. Jeśli ekran MokManager minie, zgłoś klucz ponownie.':
        'Enable Secure Boot in UEFI only after the key is confirmed. If the MokManager screen times out, enroll the key again.',
    'Błąd':
        'Error',
    'Restart':
        'Restart',
    'Secure Boot — hasło jednorazowe':
        'Secure Boot — one-time password',
    'Secure Boot jest włączony. Sterownik zostanie podpisany kluczem DKMS, a program zgłosi ten klucz do zaufanych (MOK).\n\nUstal teraz hasło jednorazowe (min. 8 znaków, tylko litery i cyfry). Po restarcie pojawi się niebieski ekran MokManager — tam wpiszesz to hasło jeden raz, żeby potwierdzić klucz. Zapisz je sobie: MokManager ma układ klawiatury US.':
        'Secure Boot is enabled. The driver will be signed with the DKMS key, and the program will enroll that key as trusted (MOK).\n\nChoose a one-time password now (at least 8 characters, letters and digits only). After the restart a blue MokManager screen appears — type this password there once to confirm the key. Write it down: MokManager uses the US keyboard layout.',
    'Hasło:':
        'Password:',
    'Powtórz hasło:':
        'Repeat password:',
    'Hasła się różnią':
        'Passwords differ',
    'Oba pola muszą zawierać to samo hasło.':
        'Both fields must contain the same password.',
    'Nieprawidłowe hasło':
        'Invalid password',
    'Hasło musi mieć co najmniej 8 znaków i składać się tylko z liter (bez polskich znaków) i cyfr.':
        'The password must have at least 8 characters, letters (no accented ones) and digits only.',
    'Nie udało się przygotować hasła (mokutil).':
        'Could not prepare the password (mokutil).',
    'Secure Boot — co zrobić po restarcie':
        'Secure Boot — what to do after the restart',
    'Secure Boot włączony, klucz DKMS zgłoszony (MOK)':
        'Secure Boot enabled, DKMS key enrolled (MOK)',
    'Klucz DKMS czeka na potwierdzenie — uruchom komputer ponownie i zatwierdź go na ekranie MokManager.':
        'The DKMS key is waiting for confirmation — restart and confirm it on the MokManager screen.',
    'Zgłaszanie klucza DKMS do Secure Boot (MOK)':
        'Enrolling the DKMS key for Secure Boot (MOK)',
    'Zgłaszanie klucza akmods do Secure Boot (MOK)':
        'Enrolling the akmods key for Secure Boot (MOK)',
    'Przygotowanie klucza akmods do podpisania modułu':
        'Preparing the akmods key for signing the module',
    'Kontrola podpisu modułu (akmods)':
        'Checking the module signature (akmods)',
    'Kontrola podpisu modułu (DKMS)':
        'Checking the module signature (DKMS)',
    'Instalacja narzędzi akmods i mokutil nie powiodła się':
        'Installing the akmods and mokutil tools failed',
    'Nie udało się utworzyć klucza akmods (kmodgenca)':
        'Could not create the akmods key (kmodgenca)',
    'Brak certyfikatu akmods':
        'The akmods certificate is missing',
    'Przebudowanie modułu z podpisem nie powiodło się':
        'Rebuilding the module with a signature failed',
    'Moduł nvidia nie jest podpisany dla żadnego jądra — zgłoszenie klucza nic nie da':
        'The nvidia module is not signed for any kernel — enrolling the key would not help',
    # audit 1.2.0, D3 — texts the English interface still showed in Polish
    'Moduł nvidia nie jest podpisany dla uruchomionego jądra — zgłoszenie klucza nic nie da':
        'The nvidia module for the running kernel is not signed — enrolling the key would not help',
    'Wymuszanie nouveau w initramfs (wczesny KMS)':
        'Forcing nouveau into the initramfs (early KMS)',
    'Zgłaszanie klucza MOK Ubuntu do Secure Boot':
        'Enrolling the Ubuntu MOK key for Secure Boot',
    'wykrywanie...': 'detecting...',
    'Brak certyfikatu DKMS — moduł nie został podpisany':
        'The DKMS certificate is missing — the module was not signed',
    'Brak klucza MOK Ubuntu': 'The Ubuntu MOK key is missing',
    'Brak nagłówków jądra — zrestartuj komputer i spróbuj ponownie':
        'Kernel headers are missing — restart the computer and try again',
    'Brak nagłówków uruchomionego jądra — zaktualizuj system, zrestartuj komputer i spróbuj ponownie':
        'Headers for the running kernel are missing — update the system, restart the computer and try again',
    'Brak update-secureboot-policy (pakiet shim-signed) — nie da się utworzyć klucza MOK Ubuntu':
        'update-secureboot-policy is missing (shim-signed package) — the Ubuntu MOK key cannot be created',
    'Instalacja pakietu dkms nie powiodła się': 'Installing the dkms package failed',
    'Klucz nie czeka na potwierdzenie': 'The key is not waiting for confirmation',
    'Nie udało się utworzyć klucza DKMS': 'Could not create the DKMS key',
    'Nie udało się utworzyć klucza MOK Ubuntu': 'Could not create the Ubuntu MOK key',
    'Włączenie repozytorium NVIDIA nie powiodło się': 'Enabling the NVIDIA repository failed',
    'mokutil --import nie powiodło się': 'mokutil --import failed',
    'Klucz sterownika został zgłoszony, zanim instalacja się przerwała, więc niebieski ekran MokManager i tak pojawi się przy najbliższym restarcie. Zatwierdź klucz — przyda się przy ponownej instalacji.':
        'The driver key was enrolled before the installation stopped, so the blue MokManager screen will appear at the next restart anyway. Confirm the key — it will be needed when you install again.',
    'Trwa instalacja sterownika — zgłoszenie klucza będzie możliwe po jej zakończeniu.':
        'A driver installation is running — the key can be enrolled once it finishes.',
    'Zgłaszanie klucza w toku': 'Key enrollment in progress',
    'Wykrywanie pakietów': 'Detecting packages',
    'Lista sterowników z repozytorium jeszcze się wczytuje — spróbuj ponownie za chwilę.':
        'The list of repository drivers is still loading — try again in a moment.',
    'Brak pakietu sterownika': 'No driver package',
    'Nie udało się wykryć pakietu sterownika w repozytorium. Odśwież listę pakietów (sudo apt update) i sprawdź połączenie z internetem, a potem uruchom program ponownie.':
        'Could not detect a driver package in the repository. Refresh the package list (sudo apt update) and check the internet connection, then start the program again.',
    'Trwa zgłaszanie klucza do Secure Boot. Poczekaj na jego zakończenie, zanim zamkniesz program.':
        'The Secure Boot key is being enrolled. Wait for it to finish before closing the program.',
    'Nieoczekiwana odpowiedź mokutil --test-key — klucz nie został zgłoszony':
        'Unexpected answer from mokutil --test-key — the key was not enrolled',
    'Program zgłosi klucz sterownika do zaufanych (MOK) — tak, jak opisuje RPM Fusion. Moduł bez podpisu zostanie przebudowany. Bez tego przy włączonym Secure Boot sterownik się nie załaduje.\n\nUstal teraz hasło jednorazowe (min. 8 znaków, tylko litery i cyfry). Po restarcie pojawi się niebieski ekran MokManager — tam wpiszesz to hasło jeden raz, żeby potwierdzić klucz. Zapisz je sobie: MokManager ma układ klawiatury US.':
        'The program will enroll the driver key as trusted (MOK) — the way RPM Fusion describes it. A module without a signature will be rebuilt. Without this the driver will not load with Secure Boot on.\n\nChoose a one-time password now (at least 8 characters, letters and digits only). After the restart a blue MokManager screen will appear — type this password there once to confirm the key. Write it down: MokManager uses the US keyboard layout.',
    'Secure Boot jest teraz wyłączony, więc sterownik zadziała od razu. Jeśli jednak kiedyś zostanie włączony (ręcznie albo przez aktualizację lub reset BIOS-u), system uruchomi się z czarnym ekranem — chyba że klucz sterownika będzie wcześniej zgłoszony do zaufanych (MOK).\n\nZgłosić klucz teraz? To jedno hasło jednorazowe i jeden niebieski ekran po restarcie.':
        'Secure Boot is off now, so the driver will work right away. If it is ever turned on (by hand, or by a BIOS update or reset), the system will start with a black screen — unless the driver key has been enrolled as trusted (MOK) beforehand.\n\nEnroll the key now? It takes one one-time password and one blue screen after the restart.',
    "Klucz DKMS czeka już na potwierdzenie. Po instalacji"
    " i restarcie zatwierdź go na niebieskim ekranie"
    " MokManager hasłem ustalonym przy zgłoszeniu.":
        "The DKMS key is already waiting for confirmation. After the"
        " installation and a restart, confirm it on the blue MokManager"
        " screen with the password set when it was enrolled.",
    'Secure Boot — zgłosić klucz na zapas?':
        'Secure Boot — enroll the key in advance?',
    'Secure Boot jest teraz wyłączony, więc sterownik zadziała od razu. Jeśli jednak kiedyś zostanie włączony (ręcznie albo przez aktualizację lub reset BIOS-u), system uruchomi się z czarnym ekranem — chyba że klucz sterownika będzie wcześniej zgłoszony do zaufanych (MOK), jak zaleca wiki Debiana.\n\nZgłosić klucz teraz? To jedno hasło jednorazowe i jeden niebieski ekran po restarcie.':
        'Secure Boot is off now, so the driver will work right away. If it is ever turned on (by hand, or by a BIOS update or reset), the system will start with a black screen — unless the driver key has been enrolled as trusted (MOK) beforehand, as the Debian wiki recommends.\n\nEnroll the key now? It takes one one-time password and one blue screen after the restart.',
    'Ustal hasło jednorazowe (min. 8 znaków, tylko litery i cyfry). Po restarcie pojawi się niebieski ekran MokManager — tam wpiszesz to hasło jeden raz, żeby potwierdzić klucz. Zapisz je sobie: MokManager ma układ klawiatury US.':
        'Choose a one-time password (at least 8 characters, letters and digits only). After the restart a blue MokManager screen appears — type this password there once to confirm the key. Write it down: MokManager uses the US keyboard layout.',
    'Secure Boot możesz włączyć w UEFI dopiero po potwierdzeniu klucza.':
        'Turn Secure Boot on in UEFI only after the key has been confirmed.',
    'Secure Boot — zanim go włączysz':
        'Secure Boot — before you turn it on',
    'Klucz sterownika nie jest zgłoszony. Zanim kiedykolwiek włączysz Secure Boot w UEFI, otwórz w programie Diagnostykę i kliknij „Zgłoś klucz DKMS (Secure Boot)...” — inaczej system uruchomi się z czarnym ekranem.':
        'The driver key is not enrolled. Before you ever turn Secure Boot on in UEFI, open Diagnostics in this program and click "Enroll DKMS key (Secure Boot)..." — otherwise the system will start with a black screen.',
    "Źródło pakietów:": "Package source:",
    "Repozytorium Debiana": "Debian repository",
    "Repozytorium NVIDIA": "NVIDIA repository",
    "(wymagane dla RTX 50xx)": "(required for RTX 50xx)",
    "(nie obsługuje RTX 50xx)": "(does not support RTX 50xx)",
    "(zalecane)": "(recommended)",
    "Brak sumy SHA-256 od NVIDII — pomijam porównanie":
        "No SHA-256 checksum from NVIDIA — skipping the comparison",
    "Suma SHA-256 zgodna z opublikowaną przez NVIDIĘ":
        "SHA-256 checksum matches the one NVIDIA published",
    "Suma SHA-256 NIEZGODNA z opublikowaną przez NVIDIĘ":
        "SHA-256 checksum does NOT match the one NVIDIA published",
    "Pobrany plik jest za mały": "The downloaded file is too small",
    "(seria 550 bez poprawek bezpieczeństwa)":
        "(series 550, no security fixes)",
    "oficjalne repozytorium NVIDIA": "official NVIDIA repository",
    "repozytorium Debiana": "Debian repository",
    "Sterownik z repozytorium Debiana (seria 550) nie"
    " obsługuje kart RTX 50xx — wybierz Repozytorium"
    " NVIDIA.":
        "The driver from the Debian repository (550 series) does not"
        " support RTX 50xx cards — choose the NVIDIA repository.",
    "Ta wersja sterownika nie obsługuje modułów otwartych.":
        "This driver version does not support open modules.",
    "Na RTX 50xx program zainstaluje nowsze jądro, Mesę i firmware"
    " z oficjalnych backportów Debiana.":
        "On RTX 50xx the program will install a newer kernel, Mesa and"
        " firmware from the official Debian backports.",
    "Karta RTX 50xx: jądro, Mesa i firmware zostaną"
    " zainstalowane z oficjalnych backportów Debiana.":
        "RTX 50xx card: the kernel, Mesa and firmware will be installed"
        " from the official Debian backports.",
    "Brak wersji": "No version",
    "Nie wybrano wersji sterownika do pobrania.":
        "No driver version selected for download.",
    "Gałęzie Legacy (470 i starsze) nie są już wspierane przez"
    " NVIDIĘ i mogą nie zbudować się na nowych jądrach.":
        "Legacy branches (470 and older) are no longer supported by NVIDIA"
        " and may fail to build on new kernels.",
    "Wybrana metoda:": "Selected method:",
    "Instalacja jest w pełni automatyczna. System poprosi raz"
    " o hasło administratora, a po zakończeniu zalecany jest"
    " restart komputera.":
        "Installation is fully automatic. The system will ask once for the"
        " administrator password, and a reboot is recommended afterwards.",
    "Rozpocząć instalację?": "Start the installation?",
    "Instalacja w toku": "Installation in progress",
    "Trwa instalacja sterownika. Zamknięcie programu teraz przerwałoby ją"
    " w połowie i mogło uszkodzić pakiety systemu. Poczekaj na jej"
    " zakończenie.":
        "The driver is being installed. Closing the program now would"
        " interrupt it halfway and could damage system packages. Please wait"
        " until it finishes.",
    "(nie obsługuje Twojej karty)": "(does not support your card)",
    "(zalecana dla Twojej karty)": "(recommended for your card)",
    "Architektura karty:": "Card architecture:",
    "Turing lub nowsza": "Turing or newer",
    "Twoja karta wymaga gałęzi Legacy": "Your card requires the Legacy branch",
    "najnowszy sterownik z repozytorium może jej nie"
    " obsługiwać. Najbezpieczniejsza jest metoda .run"
    " z zalecaną wersją.":
        "the newest repository driver may not support it. The safest"
        " option is the .run method with the recommended version.",
    "Sterownik z repozytorium nie obsługuje już Twojej"
    " karty — użyj metody .run z zalecaną wersją.":
        "The repository driver no longer supports your card —"
        " use the .run method with the recommended version.",
    "Potwierdzenie instalacji": "Installation confirmation",
    "Brak uprawnień": "No privileges",
    "W systemie nie ma ani pkexec, ani sudo. Zainstaluj"
    " pakiet pkexec (polkit) i spróbuj ponownie.":
        "The system has neither pkexec nor sudo. Install the pkexec"
        " (polkit) package and try again.",
    "Hasło administratora": "Administrator password",
    "W systemie nie ma pkexec — podaj hasło administratora"
    " (sudo), aby przeprowadzić instalację:":
        "The system has no pkexec — enter the administrator (sudo)"
        " password to perform the installation:",
    "Błędne hasło": "Wrong password",
    "Hasło nie zostało przyjęte przez sudo — spróbuj ponownie.":
        "The password was not accepted by sudo — try again.",
    "Przygotowywanie instalacji...": "Preparing installation...",
    "Krok": "Step",
    "Pobieranie sterownika...": "Downloading driver...",
    "Instalacja zakończona pomyślnie.": "Installation completed successfully.",
    "Sukces": "Success",
    "Sterownik został zainstalowany. Aby zmiany zadziałały,"
    " uruchom komputer ponownie.":
        "The driver has been installed. Reboot the computer for the changes"
        " to take effect.",
    "Uruchomić ponownie teraz?": "Reboot now?",
    "Instalacja nie powiodła się.": "Installation failed.",
    "Błąd instalacji": "Installation error",
    "Nieznany błąd.": "Unknown error.",
    "Instalacja działa tylko na Linuksie": "Installation works only on Linux",
    "Brak poleceń pkexec i sudo — zainstaluj pakiet pkexec (polkit) lub sudo":
        "Neither pkexec nor sudo is available — install the pkexec (polkit)"
        " or sudo package",
    "Anulowano autoryzację administratora (pkexec)":
        "Administrator authorization cancelled (pkexec)",
    "Skrypt zakończył się kodem": "The script exited with code",
    "Sprawdzanie integralności pliku .run...": "Checking .run file integrity...",
    "Kopia lokalna uszkodzona — pobieram ponownie":
        "Local copy corrupted — downloading again",
    "Pobrany plik .run nie przechodzi kontroli integralności"
    " — spróbuj ponownie":
        "The downloaded .run file fails the integrity check — try again",
    "Plik {n} już pobrany — używam kopii lokalnej":
        "File {n} already downloaded — using the local copy",
    "Pobieranie:": "Downloading:",
    "Pobrano:": "Downloaded:",
    "Wersja sterownika:": "Driver version:",
    "Liczba kroków:": "Number of steps:",
    "Skrypt instalacyjny:": "Installation script:",
    "Skrypt instalacyjny przekazany potokiem (bez pliku w /tmp)":
        "Installation script passed through a pipe (no file in /tmp)",
    "BŁĄD:": "ERROR:",
    "Pełny log znajdziesz w zakładce Historia.":
        "The full log is available in the History tab.",

    # --- Installation step labels (installer.py; translated when displayed
    #     in page_install._tr_step — the prefixes alone handle labels with a
    #     dynamic package name in parentheses) ---
    "Aktualizacja initramfs": "Updating initramfs",
    "Budowanie modułu DKMS dla pozostałych jąder":
        "Building the DKMS module for the remaining kernels",
    "Budowanie modułu jądra (akmods — może potrwać kilka minut)":
        "Building the kernel module (akmods — may take a few minutes)",
    "Dodawanie oficjalnego repozytorium NVIDIA (cuda-keyring)":
        "Adding the official NVIDIA repository (cuda-keyring)",
    "Dodawanie repozytorium NVIDIA (zypper)":
        "Adding the NVIDIA repository (zypper)",
    "Instalacja firmware GPU (GSP — wymagany na kartach RTX)":
        "Installing GPU firmware (GSP — required on RTX cards)",
    "Instalacja nowszego jądra z backportów (wymagane dla RTX 50xx)":
        "Installing a newer kernel from backports (required for RTX 50xx)",
    "Instalacja sterownika": "Installing the driver",
    "Instalacja sterownika z repozytorium NVIDIA":
        "Installing the driver from the NVIDIA repository",
    "Instalacja sterownika NVIDIA z pliku .run (może potrwać kilka minut)":
        "Installing the NVIDIA driver from the .run file (may take a few"
        " minutes)",
    "Instalacja sterownika NVK / Mesa": "Installing the NVK / Mesa driver",
    "Instalacja sterownika z repozytorium (pełna aktualizacja systemu)":
        "Installing the driver from the repository (full system update)",
    "Instalacja sterownika z repozytorium (zypper)":
        "Installing the driver from the repository (zypper)",
    "Instalacja zależności do budowania modułu jądra":
        "Installing dependencies for building the kernel module",
    "Konfiguracja modprobe (blokada nouveau, modeset)":
        "Configuring modprobe (nouveau blacklist, modeset)",
    "Blokada eksperymentalnego sterownika nova":
        "Blacklisting the experimental nova driver",
    "Kontrola integralności pakietów EGL (naprawa brakujących plików)":
        "Checking EGL package integrity (repairing missing files)",
    "Odinstalowanie poprzednich sterowników": "Uninstalling previous drivers",
    "Odinstalowanie sterownika NVIDIA (jeśli obecny)":
        "Uninstalling the NVIDIA driver (if present)",
    "Odinstalowanie sterownika z repozytorium Debiana (jeśli obecny)":
        "Uninstalling the driver from the Debian repository (if present)",
    "Odinstalowanie sterownika z repozytorium NVIDIA (jeśli obecny)":
        "Uninstalling the driver from the NVIDIA repository (if present)",
    "Odświeżanie listy pakietów": "Refreshing the package list",
    "Porządkowanie usługi raportu rozruchu (opcja wyłączona)":
        "Cleaning up the boot report service (option disabled)",
    "Tworzenie migawki systemu (Timeshift — może potrwać kilka minut)":
        "Creating a system snapshot (Timeshift — may take a few minutes)",
    "Usuwanie blokady nouveau i konfiguracji NVIDIA":
        "Removing the nouveau blacklist and NVIDIA configuration",
    "Usuwanie konfliktującej odmiany sterownika":
        "Removing the conflicting driver variant",
    "Usuwanie parametrów nvidia-drm z konfiguracji GRUB":
        "Removing nvidia-drm parameters from the GRUB configuration",
    "Usuwanie sterownika z pliku .run (jeśli obecny)":
        "Removing the .run driver (if present)",
    "Usuwanie wymuszeń NVIDIA w zmiennych środowiskowych":
        "Removing NVIDIA overrides from environment variables",
    "Uzupełnianie modułu nouveau (pakiet kernel-modules)":
        "Completing the nouveau module (kernel-modules package)",
    "Włączanie oficjalnych backportów Debiana":
        "Enabling the official Debian backports",
    "Włączanie otwartych modułów jądra (makro RPMFusion)":
        "Enabling open kernel modules (RPMFusion macro)",
    "Włączanie raportu rozruchu (diagnostyka po restarcie)":
        "Enabling the boot report (diagnostics after reboot)",
    "Włączanie repozytorium RPMFusion (free + nonfree)":
        "Enabling the RPMFusion repository (free + nonfree)",
    "Włączanie sekcji contrib / non-free / non-free-firmware":
        "Enabling the contrib / non-free / non-free-firmware sections",

    # --- GPU Monitor ---
    "Oczekiwanie na dane z GPU...": "Waiting for GPU data...",
    "Statystyki na żywo": "Live statistics",
    "Temperatura:": "Temperature:",
    "Użycie GPU:": "GPU usage:",
    "Pamięć VRAM:": "VRAM memory:",
    "Pobór mocy:": "Power draw:",
    "Wentylator:": "Fan:",
    "Sterownik": "Driver",
    "brak danych": "no data",
    "Monitor niedostępny": "Monitor unavailable",
    "Monitor wymaga sterownika NVIDIA (nvidia-smi). Przy NVK /"
    " nouveau statystyki nie są dostępne.":
        "The monitor requires the NVIDIA driver (nvidia-smi). With NVK /"
        " nouveau, statistics are not available.",

    # --- Diagnostics ---
    "Diagnostyka sprawdza stan sterownika, Secure Boot, nagłówki"
    " jądra, DKMS i logi. Uruchom ją, gdy coś nie działa.":
        "Diagnostics checks the driver state, Secure Boot, kernel headers,"
        " DKMS and logs. Run it when something is not working.",
    "Uruchom diagnostykę": "Run diagnostics",
    "Zapisz raport...": "Save report...",
    "Kontrola": "Check",
    "Status": "Status",
    "Szczegóły": "Details",
    "Trwa sprawdzanie systemu...": "Checking the system...",
    "Wykryto problemy:": "Problems detected:",
    "błędów": "errors",
    "ostrzeżeń": "warnings",
    "System działa, ale jest": "The system works, but there are",
    "Wszystkie kontrole zakończone pomyślnie": "All checks passed",
    "Zapisz raport diagnostyczny": "Save diagnostic report",
    "Pliki tekstowe (*.txt)": "Text files (*.txt)",
    "Zapisano": "Saved",
    "Raport zapisany w:": "Report saved to:",
    "Błąd zapisu": "Save error",
    "Nie udało się zapisać raportu:": "Failed to save the report:",
    "UWAGA": "WARNING",
    "BŁĄD": "ERROR",

    # --- Diagnostic checks (diagnostics.py) ---
    "Karta graficzna NVIDIA": "NVIDIA graphics card",
    "Wykryto:": "Detected:",
    "Nie wykryto karty NVIDIA (lspci) — sterownik nie ma czego obsługiwać":
        "No NVIDIA card detected (lspci) — there is nothing for the driver"
        " to handle",
    "Zainstalowany sterownik": "Installed driver",
    "Brak aktywnego sterownika NVIDIA (ani proprietary, ani nouveau)":
        "No active NVIDIA driver (neither proprietary nor nouveau)",
    "Moduł jądra": "Kernel module",
    "Moduł nvidia obsługuje kartę": "The nvidia module is driving the card",
    "Moduł nvidia jest załadowany, ale NIE przejął karty — sterownik nie"
    " działa, szczegóły w kontroli „Log jądra”":
        "The nvidia module is loaded but did NOT take over the card — the"
        " driver is not working, see the \"Kernel log\" check for details",
    "Moduł nouveau obsługuje kartę (NVK)":
        "The nouveau module is driving the card (NVK)",
    "Moduł nouveau jest załadowany, ale NIE przejął karty — sterownik nie"
    " działa (na kartach RTX typowa przyczyna to brak firmware GSP),"
    " szczegóły w kontroli „Log jądra”":
        "The nouveau module is loaded but did NOT take over the card — the"
        " driver is not working (on RTX cards the usual cause is missing GSP"
        " firmware), see the \"Kernel log\" check for details",
    "Żaden moduł graficzny NVIDIA nie jest załadowany — możliwy brak"
    " sterownika lub konieczny restart":
        "No NVIDIA graphics module is loaded — the driver may be missing or"
        " a reboot may be required",
    "Działa — GPU:": "Working — GPU:",
    "Narzędzie nvidia-smi niezainstalowane (normalne przy NVK/nouveau)":
        "The nvidia-smi tool is not installed (normal with NVK/nouveau)",
    "nvidia-smi zwraca błąd:": "nvidia-smi returns an error:",
    "brak komunikatu": "no message",
    "Zgodność wersji sterownika": "Driver version consistency",
    "Źródła sterownika": "Driver sources",
    "Kontrola dotyczy tylko openSUSE": "The check applies to openSUSE only",
    "Sterownik z jednego źródła": "Driver from a single source",
    "Brak sterownika NVIDIA z repozytorium i z pliku .run":
        "No NVIDIA driver from a repository or from a .run file",
    "Sterownik z pliku .run ORAZ pakiety z repozytorium ({n}) —"
    " moduł jądra i biblioteki mogą pochodzić z różnych wersji."
    " Zostaw jedno źródło: nvidia-uninstall (usuwa .run) albo"
    " zypper rm pakietów.":
        "A .run driver AND repository packages ({n}) — the kernel module and"
        " the libraries may come from different releases. Keep one source:"
        " nvidia-uninstall (removes the .run one) or zypper rm the packages.",
    "Pakiety nie są zablokowane — kolejna aktualizacja systemu"
    " znów je zainstaluje.":
        "The packages are not locked — the next system update will install"
        " them again.",
    "Kontrola dotyczy tylko openSUSE i rodziny Arch":
        "The check applies to openSUSE and the Arch family only",
    "Sterownik z pliku .run ORAZ pakiety sterownika z pacmana ({p}) —"
    " najbliższa aktualizacja systemu może wciągnąć nvidia-utils"
    " i przerwać się konfliktem plików. Zainstaluj sterownik ponownie"
    " metodą .run w tym programie — przed instalacją usunie te"
    " pakiety.":
        "A .run driver AND driver packages from pacman ({p}) — the next system"
        " update may pull in nvidia-utils and abort on conflicting files."
        " Reinstall the driver with the .run method in this program — it"
        " removes these packages before installing.",
    "Pakiety wymagają sterownika z pacmana ({z}) — gdy przy ich"
    " aktualizacji pacman zapyta o dostawcę, nie wybieraj"
    " nvidia-utils ani lib32-nvidia-utils: kolidują z plikami"
    " sterownika .run.":
        "Packages require a driver from pacman ({z}) — when pacman asks for a"
        " provider while updating them, do not pick nvidia-utils or"
        " lib32-nvidia-utils: they conflict with the .run driver's files.",
    "Blokada pakietów NVIDIA w zypperze (ochrona instalacji .run)":
        "Locking the NVIDIA packages in zypper (protects the .run install)",
    "Moduł nvidia nieaktywny — pominięto": "nvidia module inactive — skipped",
    "Moduł jądra ({k}) ≠ biblioteki ({u}) — wymagany restart lub"
    " ponowna instalacja":
        "Kernel module ({k}) ≠ libraries ({u}) — a reboot or reinstallation"
        " is required",
    "Moduł i biblioteki zgodne": "Module and libraries match",
    "Secure Boot WŁĄCZONY — niepodpisane moduły DKMS nie załadują"
    " się. Wyłącz Secure Boot w UEFI albo podpisz moduł (MOK).":
        "Secure Boot is ENABLED — unsigned DKMS modules will not load."
        " Disable Secure Boot in UEFI or sign the module (MOK).",
    "Secure Boot wyłączony": "Secure Boot disabled",
    "System uruchomiony w trybie BIOS/CSM": "System booted in BIOS/CSM mode",
    "Nie można ustalić stanu (brak narzędzia mokutil)":
        "Cannot determine the state (mokutil tool missing)",
    "Nagłówki jądra": "Kernel headers",
    "Zainstalowane dla jądra": "Installed for kernel",
    "Brak nagłówków dla jądra {k} — program doinstaluje je podczas"
    " instalacji sterownika":
        "No headers for kernel {k} — the program will install them during"
        " driver installation",
    "Blokada nouveau": "Nouveau blacklist",
    "Aktywna (plik {p})": "Active (file {p})",
    "Brak blokady nouveau (wymagana tylko dla sterownika proprietary)":
        "No nouveau blacklist (only required for the proprietary driver)",
    "Karta nie wymaga firmware GSP — pominięto":
        "The card does not require GSP firmware — skipped",
    "Aktywny sterownik NVIDIA — firmware z linux-firmware nieużywany":
        "NVIDIA driver active — firmware from linux-firmware is not used",
    "Pliki firmware GSP obecne w /lib/firmware/nvidia":
        "GSP firmware files present in /lib/firmware/nvidia",
    "Brak firmware GSP w /lib/firmware/nvidia — nouveau/NVK nie wystartuje"
    " na tej karcie. Zainstaluj pakiet linux-firmware (program zrobi to"
    " przy instalacji NVK).":
        "GSP firmware missing from /lib/firmware/nvidia — nouveau/NVK will"
        " not start on this card. Install the linux-firmware package (the"
        " program does this during NVK installation).",
    "Zmienne środowiskowe GL": "GL environment variables",
    "Brak wymuszeń sterownika NVIDIA w /etc/environment*":
        "No NVIDIA driver overrides in /etc/environment*",
    "Wpisy wymuszające sterownik NVIDIA ({n}) — teraz działają, ale po"
    " przejściu na NVK zepsują pulpit. Przykład:":
        "Entries forcing the NVIDIA driver ({n}) — they work now, but after"
        " switching to NVK they will break the desktop. Example:",
    "Zmienne wymuszają sterownik NVIDIA, którego nie ma w systemie —"
    " pulpit działa na renderowaniu programowym (CPU). Usuń wpisy:":
        "Variables force the NVIDIA driver, which is not present in the"
        " system — the desktop runs on software (CPU) rendering. Remove"
        " these entries:",
    "Plik glvnd (EGL)": "glvnd file (EGL)",
    "Sterownik NVIDIA nieaktywny — pominięto":
        "NVIDIA driver inactive — skipped",
    "10_nvidia.json obecny — EGL znajdzie sterownik":
        "10_nvidia.json present — EGL will find the driver",
    "Brak /usr/share/glvnd/egl_vendor.d/10_nvidia.json — pulpit działa na"
    " renderowaniu CPU. Napraw przeinstalowując pakiety sterownika"
    " (np. apt install --reinstall wszystkich pakietów nvidia).":
        "Missing /usr/share/glvnd/egl_vendor.d/10_nvidia.json — the desktop"
        " runs on CPU rendering. Fix it by reinstalling the driver packages"
        " (e.g. apt install --reinstall of all nvidia packages).",
    "nvidia_drm modeset=1 — Wayland OK": "nvidia_drm modeset=1 — Wayland OK",
    "nvidia_drm modeset wyłączony — Wayland może nie działać poprawnie":
        "nvidia_drm modeset disabled — Wayland may not work correctly",
    "Moduł nvidia_drm nieaktywny — pominięto":
        "nvidia_drm module inactive — skipped",
    "Moduł nvidia_drm działa, modeset=1 ustawiony w konfiguracji"
    " (parametr w /sys wymaga roota)":
        "The nvidia_drm module is active, modeset=1 set in the configuration"
        " (reading the /sys parameter requires root)",
    "Moduł nvidia_drm działa; stan modeset nieznany — odczyt parametru"
    " wymaga uprawnień administratora":
        "The nvidia_drm module is active; modeset state unknown — reading"
        " the parameter requires administrator privileges",
    "Typ sesji": "Session type",
    "Sesja graficzna:": "Graphics session:",
    "Nie wykryto typu sesji graficznej": "No graphics session type detected",
    "DKMS niezainstalowany": "DKMS not installed",
    "dkms status zwraca błąd": "dkms status returns an error",
    "Brak modułów NVIDIA w DKMS": "No NVIDIA modules in DKMS",
    "Moduł NVIDIA nie jest zbudowany:": "The NVIDIA module is not built:",
    "Log jądra": "Kernel log",
    "Brak dostępu do journalctl — pominięto":
        "No access to journalctl — skipped",
    "Błędy sterownika w logu ({n}), ostatni:":
        "Driver errors in the log ({n}), most recent:",
    "Brak błędów sterownika w bieżącym rozruchu":
        "No driver errors in the current boot",
    "Program uruchomiony poza Linuksem — diagnostyka niedostępna"
    " (tryb podglądu GUI)":
        "The program is running outside Linux — diagnostics unavailable"
        " (GUI preview mode)",
    " — dystrybucja nieobsługiwana przez program":
        " — distribution not supported by the program",
    "RAPORT DIAGNOSTYCZNY — NVIDIA Driver Installer":
        "DIAGNOSTIC REPORT — NVIDIA Driver Installer",
    "Data:": "Date:",
    "System:": "System:",
    "nieznany": "unknown",
    "[UWAGA]": "[WARN ]",
    "[BŁĄD ]": "[ERROR]",
    "Podsumowanie:": "Summary:",
    "brak sterownika NVIDIA": "no NVIDIA driver",
    "plik .run": ".run file",
    "repozytorium": "repository",
    "jądro / Mesa": "kernel / Mesa",

    # --- History ---
    "Zamknij": "Close",
    "Podwójne kliknięcie wpisu otwiera pełny log instalacji.":
        "Double-click an entry to open the full installation log.",
    "Odśwież": "Refresh",
    "Wyczyść historię": "Clear history",
    "Data": "Date",
    "Metoda": "Method",
    "Wersja": "Version",
    "Log instalacji": "Installation log",
    "Usunąć wszystkie wpisy historii wraz z plikami logów?":
        "Delete all history entries together with log files?",
    # Values stored in history.json (method, version and status in Polish)
    "Repozytorium dystrybucji": "Distribution repository",
    "Plik .run NVIDIA": "NVIDIA .run file",
    "repozytorium NVIDIA": "NVIDIA repository",
    "sukces": "success",
    "błąd": "error",
    "Brak zapisanego logu dla tego wpisu.": "No saved log for this entry.",
    "Nie można odczytać pliku logu:": "Cannot read the log file:",

    # --- Settings ---
    "Ustawienia programu": "Program settings",
    "Język interfejsu:": "Interface language:",
    "Motyw:": "Theme:",
    "Ciemny": "Dark",
    "Jasny": "Light",
    "O programie": "About",
    "Instalator sterowników NVIDIA dla dystrybucji Linux.":
        "NVIDIA driver installer for Linux distributions.",
    "Obsługiwane rodziny dystrybucji:": "Supported distribution families:",
    "Metody instalacji: NVK (Mesa), repozytorium dystrybucji,"
    " plik .run z serwerów NVIDIA.":
        "Installation methods: NVK (Mesa), distribution repository,"
        " .run file from NVIDIA servers.",
    "Język zostanie zmieniony po ponownym uruchomieniu programu.":
        "The language will change after restarting the program.",
    "Zmiana języka": "Language change",
    "Uruchomić program ponownie teraz?": "Restart the program now?",
    "Raport rozruchu:": "Boot report:",
    "Zapisuj diagnostykę grafiki po każdym rozruchu":
        "Save graphics diagnostics after every boot",
    "Instalacja włączy usługę systemową, która po każdym starcie"
    " komputera zapisuje raport o stanie grafiki (sterownik, moduły,"
    " błędy) do katalogu ~/.local/share/nvidia-installer-gui/raporty."
    " Pomaga zdiagnozować czarny ekran po instalacji sterownika."
    " Zmiana zadziała przy najbliższej instalacji; wyłączenie usunie"
    " usługę z systemu.":
        "Installation will enable a system service that saves a graphics"
        " status report (driver, modules, errors) to"
        " ~/.local/share/nvidia-installer-gui/raporty after every boot."
        " Helps diagnose a black screen after driver installation."
        " Takes effect on the next installation; unchecking removes"
        " the service from the system.",
    "Usługa raportu rozruchu zostanie włączona przy najbliższej instalacji.":
        "The boot report service will be enabled on the next installation.",
    "Usługa raportu rozruchu zostanie usunięta przy najbliższej instalacji.":
        "The boot report service will be removed on the next installation.",

    # --- Installation error messages (installer.py; "blad" markers, translated
    #     in InstallThread.run when read; the prefixes alone handle messages
    #     with a dynamic package name in parentheses) ---
    "Instalacja pakietów nie powiodła się": "Package installation failed",
    "Instalacja pakietu nie powiodła się": "Package installation failed",
    "Naprawa pakietu nie powiodła się": "Package repair failed",
    "apt-get update nie powiodło się": "apt-get update failed",
    "Aktualizacja initramfs nie powiodła się": "initramfs update failed",
    "Nie udało się zapisać makra RPM": "Failed to write the RPM macro",
    "Wyłączanie otwartych modułów jądra (makro RPMFusion)":
        "Disabling open kernel modules (RPMFusion macro)",
    "Repozytorium nie ma już zamkniętych modułów jądra (pakiet nvidia-dkms), a Twoja karta nie obsługuje otwartych — użyj metody .run z zalecaną wersją":
        "The repository no longer carries closed kernel modules (the nvidia-dkms package) and your card does not support open ones — use the .run method with the recommended version",
    "Budowanie modułu jądra nie powiodło się": "Building the kernel module failed",
    "Instalacja pakietu cuda-keyring nie powiodła się":
        "Installing the cuda-keyring package failed",
    "Instalacja pakietów Mesa nie powiodła się": "Installing Mesa packages failed",
    "Instalacja pakietu linux-firmware nie powiodła się":
        "Installing the linux-firmware package failed",
    "Instalacja pakietu nvidia-gpu-firmware nie powiodła się":
        "Installing the nvidia-gpu-firmware package failed",
    "Instalacja jądra z backportów nie powiodła się":
        "Installing the kernel from backports failed",
    "Instalacja pakietów Mesa z backportów nie powiodła się":
        "Installing Mesa packages from backports failed",
    "Instalacja firmware nouveau nie powiodła się":
        "Installing nouveau firmware failed",
    "Instalacja zależności nie powiodła się": "Installing dependencies failed",
    "Dodawanie repozytorium NVIDIA nie powiodło się":
        "Adding the NVIDIA repository failed",
    "Odświeżanie repozytoriów nie powiodło się":
        "Refreshing the repositories failed",
    "Nie znaleziono pakietów sterownika NVIDIA w repozytoriach":
        "No NVIDIA driver packages found in the repositories",
    "Instalacja nagłówków jądra nie powiodła się":
        "Installing the kernel headers failed",
    "Instalator NVIDIA zwrócił błąd — szczegóły w /var/log/nvidia-installer.log":
        "The NVIDIA installer returned an error — details in"
        " /var/log/nvidia-installer.log",
    "Program Timeshift nie jest zainstalowany — zainstaluj go albo wyłącz opcję migawki":
        "Timeshift is not installed — install it or disable the snapshot option",
    "Tworzenie migawki Timeshift nie powiodło się — szczegóły w logu powyżej":
        "Creating the Timeshift snapshot failed — details in the log above",

    # --- Standard dialog buttons (app/gui/button_labels.py) ---
    # "Zamknij" is defined above
    "Anuluj": "Cancel",
    "&Tak": "&Yes",
    "&Nie": "&No",
    "Zapisz": "Save",
    "Ponów": "Retry",
    "Przerwij": "Abort",
    "Ignoruj": "Ignore",
}
