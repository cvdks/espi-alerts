# Darmowe powiadomienia ESPI/EBI na telefon

Skrypt co minutę sprawdza publiczną listę raportów na [gpw.pl/komunikaty](https://www.gpw.pl/komunikaty)
i gdy pojawi się raport którejś z Twoich spółek, wysyła push na telefon przez darmową aplikację **ntfy**
(opcjonalnie także przez Telegram). Bez kont, bez opłat, bez instalowania bibliotek: wystarczy Python 3.

## 1. Telefon (2 minuty)

1. Zainstaluj **ntfy** z App Store (lub Google Play).
2. W aplikacji kliknij **+** i wpisz nazwę tematu, którą sam wymyślisz, np. `espi-kowalski-7f3k9q`.
   Nazwa działa jak hasło: kto ją zna, widzi Twoje powiadomienia, więc dodaj do niej losowe znaki.
3. Tę samą nazwę wpisz w `config.json` w polu `ntfy_topic`.

## 2. Lista spółek: `config.json`

```json
{
  "companies": ["PGE POLSKA", "CD PROJEKT", "KGHM", "PLPKO0000016"],
  "keywords": [],
  "ntfy_topic": "espi-kowalski-7f3k9q",
  "interval_seconds": 60
}
```

- `companies`: fragment nazwy spółki **tak jak na gpw.pl** (np. „KGHM POLSKA MIEDŹ”, „ORLEN”) albo kod ISIN.
  Wielkość liter nie ma znaczenia. Wpisz za krótki fragment, a złapiesz też inne spółki (np. „PKO” pasuje do kilku).
- `keywords`: opcjonalnie słowa z tytułu raportu, np. `"dywidend"`, `"umow"`: wtedy dostaniesz każdy taki raport, z dowolnej spółki.
- `"notify_all": true` = powiadomienia o wszystkich raportach. Puste listy = żadnych powiadomień.

Sprawdź dopasowanie na żywo (✔ = dostałbyś powiadomienie):

```
python3 espi_alerts.py --list
```

## 3. Uruchomienie

```
python3 espi_alerts.py --test   # testowe powiadomienie na telefon
python3 espi_alerts.py          # właściwe działanie, w pętli co ~60 s
```

Przy pierwszym uruchomieniu skrypt tylko zapamiętuje obecne raporty (żeby nie zasypać Cię starymi),
a powiadamia o wszystkich kolejnych. Stan trzyma w `state.json`.

### Opcja A: własny komputer (najszybciej, ok. 1 minuty od publikacji na gpw.pl)

Działa, dopóki komputer jest włączony i nie śpi.

**Windows:** w Harmonogramie zadań utwórz zadanie „Przy logowaniu”, program `pythonw.exe`,
argument `espi_alerts.py`, folder startowy: folder ze skryptem.

**macOS:** zapisz poniższe jako `~/Library/LaunchAgents/pl.espi.alerts.plist`
(popraw ścieżkę do folderu), potem `launchctl load ~/Library/LaunchAgents/pl.espi.alerts.plist`.

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>pl.espi.alerts</string>
  <key>ProgramArguments</key><array>
    <string>/usr/bin/python3</string><string>/SCIEZKA/espi-alerts/espi_alerts.py</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>/tmp/espi-alerts.log</string>
  <key>StandardErrorPath</key><string>/tmp/espi-alerts.log</string>
</dict></plist>
```

Darmowy serwer działający 24/7 (np. Oracle Cloud Free Tier, Raspberry Pi w domu) działa tak samo:
`nohup python3 espi_alerts.py &` lub usługa systemd.

### Opcja B: GitHub Actions (za darmo, bez włączonego komputera, ale wolniej)

1. Załóż na GitHubie **publiczne** repozytorium (w publicznych minuty Actions są bez limitu;
   w prywatnym darmowy limit 2000 min/mies. nie wystarczy na sprawdzanie co 5 minut) i wrzuć do niego ten folder
   razem z `.github/workflows/espi.yml`. Lista spółek w `config.json` będzie widoczna publicznie.
2. W `config.json` zostaw `ntfy_topic` pusty, a temat dodaj jako sekret:
   *Settings → Secrets and variables → Actions → New repository secret*, nazwa `NTFY_TOPIC`.
3. W zakładce *Actions* włącz workflow i uruchom go raz ręcznie (*Run workflow*).

Uwaga: GitHub nie gwarantuje uruchamiania „co 5 minut”. W tym repozytorium przerwy między uruchomieniami
wynosiły w praktyce około 3–10 godzin, więc alert może przyjść z kilkugodzinnym opóźnieniem.
Do alertów „od razu” lepsza jest opcja A.

Gdy gpw.pl nie odpowiada, skrypt ponawia próbę, a zaległe raporty nadrabia przy następnym uruchomieniu.
Kończy się błędem (i mailem z GitHuba) dopiero, gdy od co najmniej 12 godzin nie udało się żadne sprawdzenie.

## Telegram zamiast (lub obok) ntfy

Utwórz bota przez @BotFather, wyślij mu dowolną wiadomość, odczytaj swój `chat_id` z
`https://api.telegram.org/bot<TOKEN>/getUpdates` i wpisz `telegram_token` oraz `telegram_chat_id` w `config.json`
(albo jako sekrety `TELEGRAM_TOKEN`, `TELEGRAM_CHAT_ID` w GitHubie).

## Ograniczenia

- Źródłem jest strona GPW. Raport trafia tam zwykle w ciągu kilku minut od publikacji w ESPI,
  ale płatne serwisy z bezpośrednim dostępem do PAP mogą być o chwilę szybsze.
- Jeśli GPW zmieni wygląd strony, skrypt może przestać rozpoznawać raporty (zobaczysz w logu „pusta lista”).
- Raporty z NewConnect (EBI) też są na tej liście.
