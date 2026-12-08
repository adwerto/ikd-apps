# Inteligentny Komfort Domu — repozytorium App

[Dodaj repozytorium do Home Assistant](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Fadwerto%2Fikd-apps)

Doradca ogrzewania Home Assistant OS (aarch64). Pakiet przeznaczony do istniejącej instalacji IKD. Analizuje komfort i pogodę; sam nie wysyła nastaw CO.

## Aktualizacje

Po jednorazowym dodaniu adresu tego repozytorium do sklepu App oraz migracji danych HA pobiera nowe wydania z domyślnej gałęzi. Użytkownik instaluje je przyciskiem **Aktualizuj**. Budowanie obrazu odbywa się w HA; GitHub przechowuje kod. Terminal nie jest potrzebny do kolejnych wydań.

Nowa wersja staje się dostępna po opublikowaniu przetestowanego kodu i zwiększeniu `ikd_managed/config.yaml: version`. Nie publikować kolejnych wersji z tym samym numerem. Instalacja automatyczna pozostaje wyłączona.

## Pierwsze uruchomienie

Przejście z `local_ikd_managed` jest osobną migracją: adres repozytorium zmienia pełny identyfikator App. Nie uruchamiać obu instalacji jednocześnie. [Procedura migracji](MIGRATION.md) zachowuje pełne prywatne dane i dotychczasowe encje. Nowa App odmawia startu bez zweryfikowanego pakietu danych; nie wraca do starej kopii v0.2.3.

Kod nie zawiera bazy użytkownika, historii, tokenów ani rzeczywistych identyfikatorów urządzeń. Identyfikatory są ładowane z prywatnego `/data/ikd/site.json`. Nazwy encji pozostały zgodne z istniejącą instalacją; to nie jest jeszcze uniwersalny instalator dla dowolnego domu.

## Rozwój

Uruchom `python tools/validate.py`. GitHub Actions wykonuje ten sam zestaw na Linux/Python3.14. Testy znajdują się w ukrytym `.validation`, aby sklep HA nie wykrywał przykładowych manifestów jako dodatkowych App. Protokół panelu pozostaje 0.2.9; numer pakietu jest osobny.

Aktualne wydanie: **0.2.9.3**. Pakiet przeszedł testy CI i odbiór migracji istniejącej instalacji. Przy przejściu z lokalnej App należy wykonać procedurę z MIGRATION.md.
