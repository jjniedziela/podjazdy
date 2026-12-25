# Podjazdy

Zaznacz na mapie początek i koniec, dodaj punkty po drodze, a zobaczysz profil trasy, listę podjazdów i ich nachylenia.

Aplikacja to statyczna strona bez budowania i bez kluczy API:

- mapa: [OpenFreeMap](https://openfreemap.org) i [MapLibre GL JS](https://maplibre.org) (kopia w `vendor/`)
- trasa i wysokości: publiczny serwer [BRouter](https://brouter.de)
- wyszukiwanie miejsc: [Open-Meteo](https://open-meteo.com) (bez klucza, tylko do użytku niekomercyjnego, dane GeoNames), a gdy nic nie znajdzie, publiczny serwer [Photon](https://photon.komoot.io) (tylko do okazjonalnego użycia)
- cieniowanie terenu: [Terrain Tiles](https://github.com/tilezen/joerd/blob/master/docs/attribution.md)

Zielone punkty (kafelki wektorowe w `punkty/`) to najwyższe miejsca dostępne drogą: przełęcze, końce dróg i szczyty z podjazdem o przewyższeniu co najmniej 100 m. Obejmują Europę bez Rosji i Turcji, razem z Wyspami Kanaryjskimi, Maderą, Azorami, Islandią i Cyprem. Generuje je `tools/punkty.py` z danych OpenStreetMap (przez OpenFreeMap), Terrain Tiles, Natural Earth i GeoNames (przez Open-Meteo).

Lokalnie: `python3 -m http.server` w katalogu repozytorium.
