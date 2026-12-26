# Podjazdy

[English below](#english)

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

Przyciski nad mapą zawężają te punkty do przełęczy, końców dróg, szczytów, wzniesień (najwyższych miejsc drogi, która biegnie dalej) i asfaltu. Bez wyboru widać wszystko. „Asfalt” znaczy, że na górę da się wjechać drogą o twardej nawierzchni według OpenStreetMap (co najmniej 100 m w pionie i połowa najlepszego podjazdu); drogi od trzeciorzędnych w górę bez opisu są uznane za twarde. Dróg prywatnych, zamkniętych dla rowerów i nieutwardzonych nie ma na mapie wcale. Zamknięć sezonowych i zakazów tylko dla aut dane nie zawierają.

Język (polski albo angielski) zmienia przycisk na mapie. Teksty są w `index.html`: w kodzie `tx('po polsku', 'in English')`, w HTML atrybuty `data-en`.

Lokalnie: `python3 -m http.server` w katalogu repozytorium.

## English

A map for cyclists: pick a start and an end, add stops, and see the route profile, a list of climbs with their gradients, the surface and an estimated riding time. Routes can be downloaded as GPX, shared as a link or saved in the browser. The button on the map switches between Polish and English.

- Climb categories use Strava's thresholds: length in metres × average gradient in percent (Cat 4 from 8,000, Cat 3 from 16,000, Cat 2 from 32,000, Cat 1 from 64,000, HC from 80,000), counted from a 3% average.
- Riding time assumes constant power (110, 160 or 220 W), 85 kg for rider and bike, descents up to 43 km/h and no breaks.
- Surface comes from OpenStreetMap road tags. "No data" means nobody has tagged it.
- Green points are the highest places reachable by road: passes, road ends and summits with a climb of at least 100 m, across Europe except Russia and Turkey. The buttons above the map narrow them down to passes, road ends, summits, high points (where the road carries on) or paved climbs (the top can be reached on a paved road according to OpenStreetMap). Private roads, roads closed to bikes and unpaved roads are never shown; seasonal closures are not in the data.

It is a static page with no build step and no API keys. Services and data sources are listed above. To run it locally: `python3 -m http.server`.
