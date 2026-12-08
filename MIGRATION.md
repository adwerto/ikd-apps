# Jednorazowe przejście z lokalnej App

Procedura dla operatora przez MCP/API. Użytkownik nie wykonuje komend terminala.

1. Opublikować kod w ustalonym repozytorium. Zachować jego adres i gałąź: wpływają na identyfikator App. Dodać repozytorium do HA i zainstalować nową App, bez uruchamiania. Ustalić rzeczywisty nowy slug z API Supervisor.
2. Sprawdzić zależności starego sluga i hosta: panel, automatyzacje, skrypty oraz narzędzia diagnostyczne. Encje `sensor.ikd_*` i skrypty zatwierdzania CO zachowują swoje nazwy. Nie uruchamiać zatwierdzania CO podczas migracji.
3. Wykonać kopię App przez Supervisor. Zachować stary pakiet i opcje. Wyłączyć watchdog i start przy rozruchu starej App, zatrzymać ją i potwierdzić stan stopped. Starej instalacji nie usuwać.
4. Z pełnej kopii danych zatrzymanej App przygotować prywatny pakiet `/config/migration` w katalogu konfiguracji NOWEJ App. Nie używać starych `migration-v023` ani samych okresowych eksportów dwóch baz: nie zawierają pełnego aktualnego stanu.
5. Pakiet zawiera wszystkie trwałe pliki JSON i SQLite z `/data/ikd`: archiwum, heating, migration receipt, policy, audit, continuity, temperature-quality i pozostałe trwałe stany. Dodać prywatny site.json z polami thermostat_ieee i rotenso_device_id potwierdzonymi z działającej konfiguracji. Nie kopiować PID, blokad, heartbeat, tokenów środowiska ani niezatwierdzonych WAL/SHM. Bazy z WAL skonsolidować API SQLite backup przed obliczeniem sum; nie usuwać WAL w celu uzyskania pozornej spójności.
6. Obliczyć manifest.json: schema=1, source_slug=local_ikd_managed, source_stopped=true, files jako mapa nazwa→SHA256. Potwierdzenie source_stopped zapisuje operator dopiero po odczycie Supervisor. Pakiet zostaje wyłącznie w HA; nie trafia do GitHuba.
7. Uruchomić nową App. Wspólne blokady dodatkowo uniemożliwiają start obok starej. Import sprawdza kompletność, sumy, bazy, stary receipt archiwum i wyłączone wykonanie CO. Dopiero potem atomowo przenosi katalog danych.
8. Porównać liczbę i skrót rekordów archiwum, tabele heating i ciągłość ustawień. Potwierdzić co najmniej trzy cykle z jednym run_id, aktualną poradę, status API/WS, panel i wyłączone samoczynne sterowanie CO. Dopiero po odbiorze włączyć start nowej App przy rozruchu i watchdog. Po aktualizacji sprawdzić zachowanie `/data` i odczyty.

## Wycofanie

Zatrzymać nową App i potwierdzić stopped; następnie uruchomić starą z zachowanymi opcjami. Stare dane pozostają nienaruszone, ale nie zawierają analiz dopisanych przez nową App — przed wycofaniem zachować także kopię nowej. Nie scalać baz automatycznie. Nigdy nie uruchamiać obu procesów równolegle. Nie wykonywać pełnego odtworzenia HA jako sposobu cofnięcia samej migracji IKD.

Status: procedura i importer przygotowane; migracja na rzeczywistych danych jeszcze niewykonana.
