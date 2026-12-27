# Podjazdy

[English below](#english)

Zaznacz na mapie początek i koniec, dodaj punkty po drodze, a zobaczysz profil trasy, listę podjazdów i ich nachylenia, nawierzchnię i szacowany czas jazdy. Trasę możesz pobrać jako GPX, udostępnić linkiem albo zapisać w przeglądarce.

- Kategorie podjazdów: progi jak w Stravie, długość w metrach × średnie nachylenie w procentach (od 8000 kat. 4, 16 000 kat. 3, 32 000 kat. 2, 64 000 kat. 1, 80 000 HC). Liczone od 3% średniego nachylenia.
- Czas: stała moc, zjazdy do 43 km/h, bez postojów i bez wiatru. FTP, wagę i masę roweru wpisujesz sam; zostają w przeglądarce. Bez nich czas jest dla przykładowego kolarza (200 W, 75 kg, rower 10 kg).
- Moc: aplikacja dobiera ją do czasu jazdy (ok. 105% FTP na 20 minut, 100% na godzinę, 90% na dwie, 75% na pięć; tabela `HOLD`, powyżej godziny to przybliżenie), a suwakiem ustawisz własną.
- Zakres przy czasie („zwykle 47–55 min”) ma objąć ok. 4 przejazdy na 5. Składa typowe błędy: mocy (5% przy FTP, więcej poniżej 20 minut i powyżej godziny, 2% przy mocy z suwaka), masy i wysokości (2%), opon, oporu powietrza (15%), wiatru (2 m/s) i prędkości na zjazdach. To założenia, niesprawdzone na prawdziwych przejazdach.
- Dokładność liczenia: czas i nachylenia trasy liczone są co ok. 10 m, po wygładzeniu wysokości na 100 m w każdą stronę. Karty podjazdów mają profil z 12 odcinków.
- Obraz: karta z czasem i profilem do wysłania. Jest na niej moc i W/kg, bez wagi.
- Nawierzchnia: znaczniki dróg z OpenStreetMap. „Brak danych” znaczy, że nikt jej tam nie opisał.

Aplikacja to statyczna strona bez budowania i bez kluczy API:

- mapa: [OpenFreeMap](https://openfreemap.org) i [MapLibre GL JS](https://maplibre.org) (kopia w `vendor/`)
- trasa i wysokości: publiczny serwer [BRouter](https://brouter.de)
- wyszukiwanie miejsc: [Open-Meteo](https://open-meteo.com) (bez klucza, tylko do użytku niekomercyjnego, dane GeoNames), a gdy nic nie znajdzie, publiczny serwer [Photon](https://photon.komoot.io) (tylko do okazjonalnego użycia)
- cieniowanie terenu: [Terrain Tiles](https://github.com/tilezen/joerd/blob/master/docs/attribution.md)

Zielone punkty (kafelki wektorowe w `punkty/`) to najwyższe miejsca dostępne drogą: przełęcze, końce dróg i szczyty z podjazdem o przewyższeniu co najmniej 100 m. Obejmują Europę bez Rosji i Turcji, razem z Wyspami Kanaryjskimi, Maderą, Azorami, Islandią i Cyprem. Generuje je `tools/punkty.py` z danych OpenStreetMap (przez OpenFreeMap), Terrain Tiles, Natural Earth i GeoNames (przez Open-Meteo).

Przyciski nad mapą zawężają te punkty do przełęczy, końców dróg, szczytów, wzniesień (najwyższych miejsc drogi, która biegnie dalej) i asfaltu. Bez wyboru widać wszystko. „Asfalt” znaczy, że na górę da się wjechać drogą o twardej nawierzchni według OpenStreetMap (co najmniej 100 m w pionie i połowa najlepszego podjazdu); drogi od trzeciorzędnych w górę bez opisu są uznane za twarde. Dróg prywatnych, zamkniętych dla rowerów i nieutwardzonych nie ma na mapie wcale. Zamknięć sezonowych i zakazów tylko dla aut dane nie zawierają.

Dotknięcie punktu pokazuje podjazdy na niego, najwyżej trzy, z różnych stron. Ich początki, długość i mały profil są policzone z góry na siatce ok. 20 m (początek to miejsce, od którego droga wznosi się średnio co najmniej o 2,5%, do 30 km od szczytu), więc długość jest przybliżona. Po otwarciu podjazdu trasę i dokładny profil liczy BRouter. „Podjazdy na mapie” to lista podjazdów na punkty widoczne na ekranie, od największego przewyższenia.

Nazwy punktów dla wyszukiwarki leżą w `nazwy/`, w plikach według dwóch pierwszych liter słowa. Są tam przełęcze, szczyty i podjazdy od 300 m przewyższenia.

Język (polski albo angielski) zmienia przycisk na mapie. Teksty są w `index.html`: w kodzie `tx('po polsku', 'in English')`, w HTML atrybuty `data-en`.

Lokalnie: `python3 -m http.server` w katalogu repozytorium.

## English

A map for cyclists: pick a start and an end, add stops, and see the route profile, a list of climbs with their gradients, the surface and an estimated riding time. Routes can be downloaded as GPX, shared as a link or saved in the browser. The button on the map switches between Polish and English.

- Climb categories use Strava's thresholds: length in metres × average gradient in percent (Cat 4 from 8,000, Cat 3 from 16,000, Cat 2 from 32,000, Cat 1 from 64,000, HC from 80,000), counted from a 3% average.
- Riding time assumes constant power, descents up to 43 km/h, no wind and no breaks. Enter your FTP, weight and bike weight (kept in your browser); until then the time is for a sample rider (200 W, 75 kg, 10 kg bike). Power is set to match the duration (about 105% of FTP for 20 minutes, 100% for an hour, 90% for two, 75% for five) and you can change it with the slider.
- The range next to the time ("usually 47–55 min") is meant to cover about 4 rides in 5. It combines typical errors in power (5% at FTP, more under 20 minutes and beyond an hour, 2% for power set with the slider), weight and elevation (2%), tyres, air resistance (15%), wind (2 m/s) and descending speed. These are assumptions, not checked against real rides.
- Route times and gradients are computed about every 10 m, after smoothing elevation over 100 m each way. Climb cards use a 12-section profile.
- Tap a green point to see the climbs to it, up to three from different sides. "Climbs on the map" lists the climbs to all points on the screen. Lengths there are approximate; opening a climb gives the exact route and profile. "Image" makes a picture with the time and profile to share.
- Surface comes from OpenStreetMap road tags. "No data" means nobody has tagged it.
- Green points are the highest places reachable by road: passes, road ends and summits with a climb of at least 100 m, across Europe except Russia and Turkey. The buttons above the map narrow them down to passes, road ends, summits, high points (where the road carries on) or paved climbs (the top can be reached on a paved road according to OpenStreetMap). Private roads, roads closed to bikes and unpaved roads are never shown; seasonal closures are not in the data.

It is a static page with no build step and no API keys. Services and data sources are listed above. To run it locally: `python3 -m http.server`.
