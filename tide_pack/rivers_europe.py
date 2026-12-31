"""Europe's rivers, fjords and nearly closed bays with tides of their own.

Drawn as rivers.py's are: (latitude, longitude, name, tide). Here a tide is
mostly ("T", lat, lon): the waves of the gauge at that place as published in
TICON-4, which published_gauges.json keeps for the gauges asked for here.

Left out, for want of a gauge we may use: the Seine above Honfleur, the
Scheldt above the border (Antwerp), the Adour above Boucau, the Shannon above
Kilrush, and the insides of the Tagus, the Sado and the Guadalquivir.
"""

T = "T"
BREMERHAVEN = (T, 53.547, 8.569)
HOOK = (T, 51.992, 4.008)
BORDEAUX = (T, 44.86, -0.553)

RIVERS = (
    # Germany
    ("Elbe, mouth", 2500, (
        (53.868, 8.735, "Cuxhaven", (T, 53.869, 8.718)),
        (53.850, 8.880, "Otterndorf", (T, 53.837, 8.872)),
        (53.868, 9.030, "Belum", (T, 53.856, 9.031)),
        (53.880, 9.150, "Brunsbüttel", (T, 53.889, 9.15)))),
    ("Elbe", 1600, (
        (53.880, 9.150, "Brunsbüttel", (T, 53.889, 9.15)),
        (53.865, 9.280, "Brokdorf", (T, 53.863, 9.316)),
        (53.780, 9.400, "Glückstadt", (T, 53.786, 9.411)),
        (53.725, 9.450, "Kollmar", (T, 53.731, 9.46)),
        (53.670, 9.505, "Grauerort", (T, 53.681, 9.496)),
        (53.628, 9.535, "Stadersand", (T, 53.63, 9.527)),
        (53.600, 9.585, "Hetlingen", (T, 53.609, 9.584)),
        (53.572, 9.640, "Lühe", (T, 53.572, 9.633)),
        (53.562, 9.705, "Wedel", (T, 53.568, 9.703)),
        (53.550, 9.800, "Blankenese", (T, 53.536, 9.792)),
        (53.541, 9.900, "Hamburg, Teufelsbrück", None),
        (53.544, 9.965, "Hamburg", None),
        (53.532, 10.020, "Hamburg, Norderelbe", None),
        (53.480, 10.055, "Hamburg, Moorfleet", None),
        (53.432, 10.090, "Bunthaus", (T, 53.429, 10.101)),
        (53.400, 10.180, "Zollenspieker", (T, 53.399, 10.185)),
        (53.428, 10.300, "Altengamme", (T, 53.431, 10.297)),
        (53.425, 10.336, "Geesthacht", (T, 53.425, 10.336)))),
    ("Stör", 700, (
        (53.827, 9.400, "Stör, mouth", (T, 53.786, 9.411)),
        (53.880, 9.460, "Stör", None),
        (53.924, 9.501, "Itzehoe", (T, 53.924, 9.501)))),
    ("Este", 400, (
        (53.536, 9.792, "Cranz", (T, 53.536, 9.792)),
        (53.480, 9.703, "Buxtehude", (T, 53.48, 9.703)))),
    ("Pinnau", 400, (
        (53.671, 9.558, "Pinnau", (T, 53.671, 9.558)),
        (53.678, 9.677, "Uetersen", (T, 53.678, 9.677)))),
    ("Weser", 1300, (
        (53.547, 8.560, "Bremerhaven", BREMERHAVEN),
        (53.464, 8.495, "Nordenham", (T, 53.464, 8.488)),
        (53.383, 8.495, "Rechtenfleth", (T, 53.383, 8.502)),
        (53.320, 8.490, "Brake", (T, 53.318, 8.488)),
        (53.265, 8.485, "Elsfleth", (T, 53.265, 8.482)),
        (53.206, 8.515, "Farge", (T, 53.206, 8.511)),
        (53.171, 8.621, "Vegesack", (T, 53.171, 8.621)),
        (53.121, 8.713, "Bremen, Oslebshausen", (T, 53.121, 8.713)),
        (53.075, 8.805, "Bremen", (T, 53.075, 8.805)))),
    ("Hunte", 500, (
        (53.223, 8.461, "Hunte, mouth", (T, 53.223, 8.461)),
        (53.202, 8.448, "Huntebrück", (T, 53.202, 8.448)),
        (53.170, 8.379, "Hollersiel", (T, 53.17, 8.379)),
        (53.142, 8.235, "Oldenburg", (T, 53.142, 8.235)))),
    ("Ems", 1500, (
        (53.329, 7.031, "Knock", (T, 53.329, 7.031)),
        (53.330, 7.187, "Emden", (T, 53.338, 7.187)),
        (53.323, 7.261, "Pogum", (T, 53.323, 7.261)))),
    ("Ems, upper", 700, (
        (53.323, 7.261, "Pogum", (T, 53.323, 7.261)),
        (53.294, 7.397, "Terborg", (T, 53.294, 7.397)),
        (53.217, 7.427, "Leer", (T, 53.217, 7.427)),
        (53.163, 7.373, "Weener", (T, 53.163, 7.373)),
        (53.110, 7.366, "Papenburg", (T, 53.11, 7.366)))),
    ("Eider", 1200, (
        (54.266, 8.850, "Eider barrier", (T, 54.266, 8.85)),
        (54.316, 8.951, "Tönning", (T, 54.316, 8.951)),
        (54.370, 9.096, "Friedrichstadt", (T, 54.37, 9.096)))),
    # The Netherlands. Only gauges read since the Delta dams.
    ("New Waterway", 900, (
        (51.985, 4.050, "Hook of Holland", (T, 51.978, 4.12)),
        (51.978, 4.120, "Hook of Holland", (T, 51.978, 4.12)),
        (51.918, 4.250, "Maassluis", (T, 51.918, 4.25)),
        (51.900, 4.349, "Vlaardingen", (T, 51.9, 4.349)),
        (51.907, 4.464, "Rotterdam", None),
        (51.917, 4.500, "Rotterdam", (T, 51.92, 4.5)))),
    ("Lek", 600, (
        (51.917, 4.500, "Rotterdam", (T, 51.92, 4.5)),
        (51.910, 4.560, "Krimpen", None),
        (51.891, 4.629, "Krimpen aan de Lek", (T, 51.891, 4.629)),
        (51.943, 4.851, "Schoonhoven", (T, 51.943, 4.851)))),
    ("Hollandse IJssel", 400, (
        (51.916, 4.578, "Krimpen aan den IJssel", (T, 51.916, 4.578)),
        (52.007, 4.715, "Gouda", (T, 52.007, 4.721)))),
    ("Oude Maas", 600, (
        (51.862, 4.334, "Spijkenisse", (T, 51.862, 4.334)),
        (51.830, 4.452, "Goidschalxoord", (T, 51.83, 4.452)),
        (51.815, 4.566, "Puttershoek", None),
        (51.820, 4.671, "Dordrecht", (T, 51.82, 4.671)))),
    ("Harlingen", 1500, (
        (53.176, 5.400, "Harlingen", (T, 53.176, 5.409)),)),
    ("Dollard", 900, (
        (53.232, 7.207, "Nieuwe Statenzijl", (T, 53.232, 7.207)),)),
    # France
    ("Loire", 1300, (
        (47.267, -2.180, "Saint-Nazaire", (T, 47.267, -2.202)),
        (47.300, -2.090, "Donges", (T, 47.306, -2.088)),
        (47.290, -2.000, "Paimboeuf", (T, 47.287, -2.0)),
        (47.277, -1.890, "Cordemais", (T, 47.277, -1.89)),
        (47.205, -1.765, "Le Pellerin", (T, 47.205, -1.765)),
        (47.193, -1.634, "Nantes, Trentemoult", (T, 47.193, -1.634)),
        (47.204, -1.574, "Nantes", (T, 47.204, -1.574)))),
    ("Charente", 700, (
        (45.970, -1.020, "Port-des-Barques", (T, 46.007, -1.174)),
        (45.946, -0.953, "Rochefort", (T, 45.946, -0.953)))),
    ("Seudre", 1200, (
        (45.853, -1.178, "Marennes", (T, 45.853, -1.178)),)),
    ("Gironde", 3000, (
        (45.580, -1.040, "Le Verdon", (T, 45.568, -1.062)),
        (45.535, -0.970, "Gironde", None),
        (45.460, -0.880, "Port Richard", (T, 45.454, -0.923)),
        (45.336, -0.760, "Lamena", (T, 45.336, -0.795)),
        (45.210, -0.710, "Pauillac", (T, 45.2, -0.744)))),
    ("Garonne", 1500, (
        (45.210, -0.710, "Pauillac", (T, 45.2, -0.744)),
        (45.117, -0.690, "Blaye", (T, 45.117, -0.7)),
        (45.040, -0.604, "Ambès", (T, 45.04, -0.604)),
        (45.003, -0.545, "Le Marquis", (T, 45.003, -0.56)),
        (44.904, -0.537, "Bassens", (T, 44.904, -0.537)),
        (44.860, -0.553, "Bordeaux", BORDEAUX),
        (44.838, -0.567, "Bordeaux", BORDEAUX))),
    ("Arcachon", 2500, (
        (44.700, -1.200, "Arcachon Bay", (T, 44.665, -1.164)),
        (44.670, -1.150, "Arcachon", (T, 44.665, -1.164)))),
    ("Adour", 500, (
        (43.527, -1.515, "Bayonne, Boucau", (T, 43.527, -1.515)),)),
    # Ireland
    ("Wexford", 2000, (
        (52.339, -6.450, "Wexford", (T, 52.339, -6.459)),)),
    # Norway: the tide is much the same all along a fjord.
    ("Hardangerfjord", 2500, (
        (59.780, 5.530, "Leirvik", (T, 59.766, 5.504)),
        (59.880, 5.750, "Husnes", None),
        (60.050, 6.000, "Rosendal", None),
        (60.200, 6.100, "Hardangerfjord", None),
        (60.370, 6.250, "Norheimsund", None),
        (60.440, 6.450, "Hardangerfjord", None),
        (60.480, 6.830, "Bruravik", (T, 60.492, 6.894)))),
    ("Sognefjord", 2500, (
        (61.100, 5.200, "Sognefjord", (T, 61.136, 5.34)),
        (61.110, 5.450, "Bøfjorden", (T, 61.136, 5.34)),
        (61.130, 5.700, "Sognefjord", None),
        (61.110, 5.950, "Sognefjord", None),
        (61.140, 6.200, "Sognefjord", None),
        (61.160, 6.450, "Vik", None),
        (61.180, 6.700, "Balestrand", None),
        (61.150, 6.950, "Sognefjord", None),
        (61.170, 7.200, "Kaupanger", (T, 61.182, 7.252)))),
    ("Trondheimsfjord", 3000, (
        (63.500, 9.750, "Trondheimsfjord, Agdenes", (T, 63.425, 9.102)),
        (63.560, 9.950, "Rissa", (T, 63.436, 10.392)),
        (63.460, 10.150, "Trondheimsfjord", (T, 63.436, 10.392)),
        (63.450, 10.400, "Trondheim", (T, 63.436, 10.392)),
        (63.520, 10.700, "Trondheimsfjord", (T, 63.436, 10.392)),
        (63.650, 10.950, "Trondheimsfjord", (T, 63.436, 10.392)),
        (63.750, 11.200, "Levanger", (T, 63.436, 10.392)))),
    ("Ofotfjord", 3000, (
        (68.430, 16.900, "Ofotfjord", (T, 68.428, 17.426)),
        (68.440, 17.150, "Ofotfjord", (T, 68.428, 17.426)),
        (68.430, 17.400, "Narvik", (T, 68.428, 17.426)))),
    ("Tromsø", 2500, (
        (69.600, 18.930, "Tromsø", (T, 69.646, 18.955)),
        (69.700, 19.000, "Tromsø", (T, 69.646, 18.955)))),
    ("Harstad", 2000, (
        (68.801, 16.560, "Harstad", (T, 68.801, 16.548)),)),
)
