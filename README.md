# Crimson Eye (3D ASCII + CRT)

Renderowane od zera w Pythonie (`pygame-ce`) szkarłatne oko **3D ASCII w stylu retro CRT**, reagujące organicznie na myszkę, z globalnym **kursorem-duchem** na Hyprlandzie, **10-sekundowym `RAGE MODE`** (śledzenie twarzy z kamerki włączane *wyłącznie* na ten moment, 4 dodatkowe oczy ASCII i spersonalizowane okienka błędów) oraz **dźwiękiem proceduralnym**.

---

## Główne funkcje

- **Gęsty renderer 3D ASCII (`148×62`) + CRT:**
  - włóknista szkarłatna tęczówka (`256×96`, krypty, pierścień *collarette*, poszarpany brzeg źrenicy),
  - brudno-blada twardówka (`bone-ivory`) z **rozgałęzionymi, pulsującymi żyłkami 3D** (`220×110`) toczącymi się wraz z obrotem oka,
  - miękki, wtopiony odblask światła (Blinn-Phong), skanlinie, winieta i poświata,
  - przełącznik `SHOW_EYELIDS` w `crimson_eye.py` (domyślnie `False` — sama odsłonięta gałka oczna; `True` włącza pełną anatomię powiek, rzęs i kącika łzowego).
- **Organiczne zachowanie:**
  - globalne śledzenie kursora przez `hyprctl cursorpos` (z fallbackiem na pozycję wewnątrz okna),
  - spokojne, rzadkie mruganie w bezczynności (co `8–15 s`), mikrosakkady, rozglądanie się po `~3 s` bezruchu,
  - kliknięcie w oko = natychmiastowe mrugnięcie i „zryw” źrenicy.
- **Glitch i globalny kursor-duch:**
  - gwałtowne potrząsanie myszką lub seria szybkich kliknięć podnosi ukryty poziom stresu i odpala **glitch CRT** (`4.2–6.0 s`, do `7.5 s`),
  - przezroczysty overlay `GtkLayerShell` (`ghost_overlay.py`, pełny `click-through`) rysuje opóźniony **kursor-duch** na całym monitorze i tymczasowo ukrywa prawdziwy kursor w Hyprlandzie (`cursor:invisible`),
  - w trakcie glitcha oko blokuje się wzrokiem na widocznym kursorze-duchu.
- **`RAGE MODE` (`10 s`, blokada wyjścia podczas glitcha):**
  - próba zamknięcia (`Esc`, `Q` lub `X`) w trakcie glitcha nie zamyka okna i uruchamia `10 s` eskalacji (każda kolejna próba dokłada `+2 s`, z limitem maks. `10 s` pozostałego czasu),
  - kursor całkowicie znika (prawdziwy i duch),
  - **kamerka włącza się wyłącznie na czas `RAGE MODE`** (`OpenCV` + `FaceDetectorYN` YuNet, `228 KB`, z rozjaśnianiem ciemnego pokoju) i **wszystkie 5 oczu** (główne + 4 dodatkowe na overlayu) wbija wzrok prosto w Twoje oczy; po `10 s` kamerka natychmiast się wyłącza,
  - spersonalizowane lokalnie okienka CRT (nazwa użytkownika z `getpass.getuser()`, godzina zależna od pory dnia, czas sesji, licznik prób).
- **Dźwięk proceduralny (`ProceduralAudio`, zero plików audio):**
  - ciche buczenie CRT `60 Hz`, atmosferyczny dźwięk obserwacji, bicie serca zsynchronizowane z żyłkami, trzaski radiowe w glitchu oraz sub-bas i dron w `RAGE MODE`.
- **Spokojne wyjście:**
  - przy zamknięciu w spokoju oko patrzy jeszcze chwilę na Ciebie, wygasza się z dźwiękiem i wyświetla pożegnalny napis CRT (ponowne `Esc` / `Q` / `X` zamyka natychmiast).

---

## Instalacja i uruchomienie

```bash
git clone https://github.com/Hir0nim/crimson-eye.git
cd crimson-eye
python3 -m venv .venv
./.venv/bin/pip install -r requirements.txt
./.venv/bin/python crimson_eye.py
```

### Wymagania opcjonalne (globalny overlay na Hyprland / Wayland)
`ghost_overlay.py` uruchamia się na systemowym `/usr/bin/python3` i korzysta z:
- `PyGObject` (`gi`) + `Gtk 3.0` + `GtkLayerShell 0.1` + `pycairo`,
- `hyprctl` (Hyprland `0.57+` Lua API do `cursor:invisible`; starsze wersje mają fallback na `hyprctl keyword`).

Bez nich program nadal działa z lokalnym kursorem-duchem wewnątrz okna.

---

## Awaryjne przywrócenie kursora

`Ctrl+C` / `SIGTERM` zawsze zamykają program natychmiast i przywracają kursor. Gdyby proces został zabity przez `kill -9` dokładnie w trakcie glitcha lub `RAGE MODE`:

```bash
hyprctl eval "hl.config({cursor = {invisible = false}})"
```

---

## Opcjonalna reguła dla Hyprland

Żeby okno zawsze otwierało się jako pływające i wyśrodkowane (`900x700`), dodaj do `~/.config/hypr/hyprland.conf`:

```ini
windowrulev2 = float, title:^(crimson-eye)$
windowrulev2 = size 900 700, title:^(crimson-eye)$
windowrulev2 = center, title:^(crimson-eye)$
```
