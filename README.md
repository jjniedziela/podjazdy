# Podjazdy

Zaznacz na mapie początek i koniec podjazdu, a zobaczysz jego profil i nachylenia.

Aplikacja to statyczna strona bez budowania i bez kluczy API:

- mapa: [OpenFreeMap](https://openfreemap.org) i [MapLibre GL JS](https://maplibre.org) (kopia w `vendor/`)
- trasa i wysokości: publiczny serwer [BRouter](https://brouter.de)
- wyszukiwanie miejsc: [Open-Meteo](https://open-meteo.com) (bez klucza, tylko do użytku niekomercyjnego, dane GeoNames), a gdy nic nie znajdzie, publiczny serwer [Photon](https://photon.komoot.io) (tylko do okazjonalnego użycia)
- cieniowanie terenu: [Terrain Tiles](https://github.com/tilezen/joerd/blob/master/docs/attribution.md)

Zielone punkty (`punkty.json`) to najwyższe miejsca dostępne drogą: przełęcze, końce dróg i szczyty z podjazdem o przewyższeniu co najmniej 100 m. Obejmują obszar 14,75–22,95°E, 48,9–51,1°N. Generuje je `tools/punkty.py` z danych OpenStreetMap (przez OpenFreeMap), Terrain Tiles i GeoNames (przez Open-Meteo).

Lokalnie: `python3 -m http.server` w katalogu repozytorium.
