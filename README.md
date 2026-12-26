# Podjazdy

Zaznacz na mapie początek i koniec, dodaj punkty po drodze, a zobaczysz profil trasy, listę podjazdów i ich nachylenia, nawierzchnię i szacowany czas jazdy. Trasę możesz pobrać jako GPX, udostępnić linkiem albo zapisać w przeglądarce.

- Kategorie podjazdów: progi jak w Stravie, długość w metrach × średnie nachylenie w procentach (od 8000 kat. 4, 16 000 kat. 3, 32 000 kat. 2, 64 000 kat. 1, 80 000 HC). Liczone od 3% średniego nachylenia.
- Czas: jazda ze stałą mocą (110, 160 albo 220 W), kolarz z rowerem 85 kg, zjazdy do 43 km/h, bez postojów.
- Nawierzchnia: znaczniki dróg z OpenStreetMap. „Brak danych” znaczy, że nikt jej tam nie opisał.

Aplikacja to statyczna strona bez budowania i bez kluczy API:

- mapa: [OpenFreeMap](https://openfreemap.org) i [MapLibre GL JS](https://maplibre.org) (kopia w `vendor/`)
- trasa i wysokości: publiczny serwer [BRouter](https://brouter.de)
- wyszukiwanie miejsc: [Open-Meteo](https://open-meteo.com) (bez klucza, tylko do użytku niekomercyjnego, dane GeoNames), a gdy nic nie znajdzie, publiczny serwer [Photon](https://photon.komoot.io) (tylko do okazjonalnego użycia)
- cieniowanie terenu: [Terrain Tiles](https://github.com/tilezen/joerd/blob/master/docs/attribution.md)

Zielone punkty (kafelki wektorowe w `punkty/`) to najwyższe miejsca dostępne drogą: przełęcze, końce dróg i szczyty z podjazdem o przewyższeniu co najmniej 100 m. Obejmują Europę bez Rosji i Turcji, razem z Wyspami Kanaryjskimi, Maderą, Azorami, Islandią i Cyprem. Generuje je `tools/punkty.py` z danych OpenStreetMap (przez OpenFreeMap), Terrain Tiles, Natural Earth i GeoNames (przez Open-Meteo).

Lokalnie: `python3 -m http.server` w katalogu repozytorium.
