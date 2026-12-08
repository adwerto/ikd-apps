# Instalacja i aktualizacja

Przy pierwszej instalacji wymagany jest import danych zgodnie z MIGRATION.md w katalogu głównym repozytorium. Domyślny start jest ręczny do czasu odbioru migracji. Opcję recovery_mode pozostawić wyłączoną; służy wyłącznie diagnostyce wcześniejszej wersji przez operatora.

Po migracji kolejne wersje instaluje się przyciskiem Aktualizuj w HA. Dane są przechowywane w prywatnym `/data/ikd`; `/config` przechowuje eksporty diagnostyczne. Nie udostępniać tych katalogów publicznie. Aktualizacja App nie jest zatwierdzeniem zmiany CO.
