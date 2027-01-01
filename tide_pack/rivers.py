"""The rivers and harbours whose tide is worked out from gauges inside them.

Each is a line of points up the water: (latitude, longitude, name, tide).
"tide" says what is known there:
  ("F", lat, lon)  the gauge at that place, from all its readings;
  ("F", lat, lon, "sea")  the same, and heights are from the sea's lowest tide,
                   though the gauge inside doesn't fall as low;
  ("U", lat, lon)  the same for a gauge that dries out: only its readings
                   above the mud count, and heights are from the sea's lowest
                   tide;
  ("D", lat, lon)  the same gauge, where the river's bed is well above the
                   sea's lowest tide: heights are from the bed;
  ("D", lat, lon, lat, lon)  the same, but heights are from the lowest tide at
                   a second gauge ("F"), near by, that doesn't dry;
  ("sea",) or ("sea", lat, lon)  the sea's own tide beside the point, or there;
  ("like", mouth lat, lon, gauge kind, lat, lon, part)  no gauge here: the
                   sea's, changed as much as at the gauge of a river like it
                   (part 0 to 1);
  ("waves", {...})  a gauge's waves as published: metres, and degrees late;
  ("low",)         between its neighbours like None, but heights are still
                   from the sea's lowest tide;
  None             between its neighbours, by distance along the line.
Rivers with no gauge we may use and none like them near by (the Ribble, the
Nith) are left out: no tide is better there than a wrong one.

The number after a river's name is how far each side of the line it reaches,
in metres.
"""

F, U, D = "F", "U", "D"
# The sound east of Islay hardly rises and falls, so the model's small error
# makes it over an hour wrong there. TICON-4's gauge (port_ellen_islay-isl-
# gbr-bodc; its credit is with gauge_fix.py's).
PORT_ELLEN = {
    "Q1": (0.0297, 336.7), "O1": (0.0833, 40.2), "P1": (0.03, 185.4),
    "K1": (0.092, 187.5), "J1": (0.0013, 225.1), "OO1": (0.0015, 11.9),
    "2N2": (0.0025, 87.4), "MU2": (0.0354, 110.2), "N2": (0.0239, 78.8),
    "NU2": (0.0056, 340.8), "M2": (0.1599, 89.3), "LDA2": (0.0121, 8.3),
    "L2": (0.0172, 19.2), "S2": (0.1424, 154.4), "K2": (0.0406, 150.1),
    "2SM2": (0.0128, 272.1), "M3": (0.0379, 104.6), "MN4": (0.0101, 45.2),
    "M4": (0.0209, 66.1), "MS4": (0.0128, 69.9), "S4": (0.003, 98.4),
    "M6": (0.0264, 114.5), "2MS6": (0.0282, 160.1), "M8": (0.0002, 352.3),
}
RIVERS = (
    ("Thames", 1500, (
        (51.514, 0.723, "Southend", (F, 51.514, 0.723)),
        (51.505, 0.58, "Canvey Island", None),
        (51.497, 0.47, "Lower Hope", None),
        (51.449, 0.39, "Gravesend", None),
        (51.455, 0.335, "Tilbury", (F, 51.457, 0.335)),
        (51.466, 0.300, "Greenhithe", None),
        (51.476, 0.225, "Dartford", None),
        (51.487, 0.180, "Erith", None),
        (51.512, 0.120, "Barking", None),
        (51.500, 0.055, "Silvertown", (F, 51.498, 0.053)),
        (51.497, 0.020, "Charlton", (F, 51.497, 0.020)),
        (51.504, -0.003, "Blackwall", None),
        (51.484, -0.008, "Greenwich", None),
        (51.490, -0.032, "South Dock", None),
        (51.507, -0.040, "Limehouse", None),
        (51.504, -0.079, "Tower Bridge", (F, 51.507, -0.079)),
        (51.501, -0.122, "Westminster", (F, 51.501, -0.124)),
        (51.484, -0.140, "Vauxhall", None),
        (51.473, -0.181, "Chelsea Harbour", None),
        (51.468, -0.213, "Putney", None),
        (51.488, -0.231, "Hammersmith", None),
        (51.472, -0.255, "Chiswick", None),
        (51.487, -0.285, "Kew", None),
        (51.479, -0.305, "Brentford", None),
        (51.462, -0.317, "Richmond", (F, 51.462, -0.316)),
        (51.446, -0.324, "Eel Pie Island", (F, 51.462, -0.316)),
        (51.431, -0.322, "Teddington", (F, 51.462, -0.316)))),
    ("Medway", 1500, (
        (51.446, 0.743, "Sheerness", (F, 51.446, 0.743)),
        (51.418, 0.690, "Medway, Kethole Reach", None),
        (51.408, 0.610, "Medway, Darnet Ness", None),
        (51.405, 0.565, "Gillingham", None),
        (51.402, 0.537, "Chatham", None),
        (51.390, 0.503, "Rochester", ("low",)),
        (51.375, 0.470, "Cuxton", None),
        (51.355, 0.455, "Halling", None),
        (51.329, 0.452, "Snodland", (D, 51.329, 0.452)))),
    ("Swale", 2000, (
        (51.416, 0.742, "Queenborough", (U, 51.416, 0.742)),
        (51.388, 0.755, "Kingsferry", None),
        (51.360, 0.815, "Conyer", None),
        (51.345, 0.885, "Faversham", None),
        (51.363, 0.960, "East Swale", ("sea", 51.375, 1.0)))),
    ("Benfleet Creek", 1200, (
        (51.520, 0.625, "Smallgains Creek", (F, 51.514, 0.723)),
        (51.540, 0.571, "Benfleet", (F, 51.514, 0.723)))),
    ("Crouch", 1500, (
        (51.622, 0.940, "Crouch entrance", ("sea", 51.62, 1.0)),
        (51.622, 0.830, "Burnham-on-Crouch",
         ("like", 51.735, 0.95, U, 51.729, 0.709, 0.6)),
        (51.640, 0.752, "Bridgemarsh", None),
        (51.637, 0.670, "North Fambridge",
         ("like", 51.735, 0.95, U, 51.729, 0.709, 1.0)),
        (51.636, 0.605, "South Woodham Ferrers",
         ("like", 51.735, 0.95, U, 51.729, 0.709, 1.1)))),
    ("Roach", 1000, (
        (51.600, 0.870, "River Roach",
         ("like", 51.735, 0.95, U, 51.729, 0.709, 0.6)),
        (51.580, 0.735, "Paglesham",
         ("like", 51.735, 0.95, U, 51.729, 0.709, 0.8)))),
    ("Blackwater", 1500, (
        (51.745, 0.945, "Blackwater entrance", ("sea", 51.735, 1.0)),
        (51.738, 0.885, "Bradwell", None),
        (51.715, 0.800, "Thirslet Creek", None),
        (51.695, 0.755, "Mayland", ("low",)),
        (51.722, 0.735, "Osea Island", None),
        (51.732, 0.705, "Heybridge Basin", (D, 51.729, 0.709)))),
    ("Colne", 1000, (
        (51.790, 1.010, "Colne entrance", ("sea", 51.78, 1.03)),
        (51.808, 1.015, "Brightlingsea", None),
        (51.852, 0.963, "Wivenhoe", (U, 51.852, 0.963)),
        (51.880, 0.930, "Colchester, the Hythe", (D, 51.852, 0.963)))),
    ("Orwell and Stour", 1200, (
        (51.948, 1.292, "Harwich", (F, 51.948, 1.292)),
        (51.990, 1.262, "Levington", None),
        (52.005, 1.205, "Pin Mill", None),
        (52.040, 1.163, "Ipswich",
         ("like", 51.78, 1.03, U, 51.852, 0.963, 0.5)))),
    ("Deben", 1000, (
        (52.000, 1.385, "Felixstowe Ferry", ("sea", 51.98, 1.42)),
        (52.040, 1.340, "Waldringfield", None),
        (52.090, 1.320, "Woodbridge", (U, 52.087, 1.317)))),
    ("Alde and Ore", 700, (  # the beach at Aldeburgh has the sea's tide
        (52.090, 1.541, "Orford", (F, 52.090, 1.541, "sea")),
        (52.143, 1.598, "Aldeburgh", None),
        (52.160, 1.530, "Iken", None),
        (52.165, 1.495, "Snape", (F, 52.165, 1.495)))),
    ("Southwold", 700, (
        (52.3158, 1.6701, "Southwold Harbour", (F, 52.316, 1.670)),
        (52.318, 1.660, "Southwold Harbour", (F, 52.316, 1.670)))),
    ("Yare", 900, (
        (52.572, 1.738, "Great Yarmouth, harbour mouth",
         (F, 52.572, 1.738)),
        (52.607, 1.723, "Great Yarmouth, Haven Bridge",
         (F, 52.607, 1.723, "sea")),
        (52.612, 1.710, "Breydon Bridge", (F, 52.612, 1.715)),
        (52.596, 1.670, "Breydon Water", None),
        (52.578, 1.650, "Burgh Castle", (F, 52.578, 1.650)),
        (52.557, 1.578, "Reedham", None),
        (52.576, 1.516, "Cantley", (F, 52.576, 1.516)),
        (52.590, 1.437, "Rockland", (F, 52.590, 1.437)),
        (52.614, 1.436, "Brundall", (F, 52.612, 1.434)))),
    ("Chet", 700, (
        (52.553, 1.560, "River Chet", (F, 52.576, 1.516)),
        (52.538, 1.482, "Loddon", (F, 52.576, 1.516)))),
    ("Waveney", 900, (
        (52.570, 1.645, "River Waveney", (F, 52.578, 1.650)),
        (52.535, 1.619, "St Olaves", (F, 52.531, 1.623)),
        (52.513, 1.650, "Somerleyton", None),
        (52.482, 1.670, "Burgh St Peter", (F, 52.482, 1.671)),
        (52.468, 1.600, "Aldeby", None),
        (52.460, 1.562, "Beccles", (F, 52.465, 1.564)))),
    ("Oulton Broad", 500, (  # not past the lock, where the sea's tide is
        (52.474, 1.704, "Oulton Broad", (F, 52.475, 1.710)),
        (52.482, 1.690, "Oulton Dyke", (F, 52.475, 1.710)))),
    ("Bure", 700, (
        (52.613, 1.723, "Great Yarmouth Yacht Station",
         (F, 52.612, 1.715)),
        (52.626, 1.700, "Three Mile House", (F, 52.626, 1.700)))),
    ("Nene", 1000, (
        (52.830, 0.215, "Nene mouth", ("sea", 52.87, 0.22)),
        (52.766, 0.195, "Sutton Bridge", None),
        (52.669, 0.160, "Wisbech", (F, 52.667, 0.159)))),
    ("Great Ouse", 1000, (
        (52.810, 0.365, "Lynn Channel", ("sea", 52.84, 0.35)),
        (52.752, 0.392, "King's Lynn", (F, 52.751, 0.393)),
        (52.677, 0.366, "Wiggenhall", (F, 52.677, 0.366)))),
    ("Welland", 1000, (
        (52.930, 0.080, "Welland mouth", ("sea", 52.93, 0.10)),
        (52.872, -0.042, "Fosdyke", (F, 52.872, -0.045)),
        (52.846, -0.101, "Surfleet", (F, 52.846, -0.101)))),
    ("Haven, Boston", 1100, (
        (52.939, 0.030, "Boston, Hobhole", (F, 52.939, 0.030)),
        (52.966, -0.023, "Boston", (F, 52.966, -0.023)),
        (52.982, -0.031, "Boston, Grand Sluice", (F, 52.966, -0.023)))),
    ("Humber", 2500, (
        (53.578, 0.100, "Spurn", (F, 53.578, 0.107)),
        (53.590, -0.060, "Grimsby", None),
        (53.635, -0.170, "Immingham", (F, 53.630, -0.188)),
        (53.690, -0.230, "Humber, Paull", None),
        (53.735, -0.325, "Hull", (U, 53.740, -0.331)),
        (53.715, -0.440, "Humber Bridge",
         (D, 53.719, -0.434, 53.677, -0.525)),
        (53.695, -0.535, "South Ferriby", (F, 53.677, -0.525)),
        (53.705, -0.600, "Brough",
         (D, 53.727, -0.586, 53.677, -0.525)))),
    ("Trent", 1000, (
        (53.690, -0.680, "Trent Falls", (F, 53.677, -0.525)),
        (53.592, -0.738, "Keadby", (F, 53.592, -0.738)))),
    ("Hull", 800, (
        (53.752, -0.333, "River Hull", (U, 53.752, -0.333)),
        (53.768, -0.330, "River Hull", (U, 53.752, -0.333)))),
    ("Ouse, Goole", 1000, (
        (53.700, -0.780, "River Ouse", (F, 53.592, -0.738)),
        (53.702, -0.875, "Goole", (F, 53.592, -0.738)))),
    ("Tees", 2000, (
        (54.625, -1.155, "Tees", (F, 54.604, -1.161)),
        (54.585, -1.220, "Middlesbrough", (F, 54.604, -1.161)),
        (54.567, -1.287, "Tees Barrage", (F, 54.604, -1.161)))),
    ("Tyne", 900, (
        (55.008, -1.440, "North Shields", (F, 55.008, -1.440)),
        (54.990, -1.490, "Jarrow", (F, 55.008, -1.440)),
        (54.967, -1.570, "Newcastle", (F, 55.008, -1.440)),
        (54.967, -1.610, "Newcastle", (F, 55.008, -1.440)))),
    ("Blyth", 800, (
        (55.129, -1.498, "Blyth", (F, 55.129, -1.495)),
        (55.137, -1.528, "Blyth", (F, 55.129, -1.495)))),
    ("Aln", 700, (
        (55.388, -1.612, "Alnmouth", ("sea", 55.39, -1.57)),
        (55.386, -1.618, "Alnmouth", ("sea", 55.39, -1.57)))),
    ("Tay", 2000, (
        (56.452, -2.870, "Tayport", (F, 56.437, -2.946)),
        (56.452, -2.955, "Dundee", (F, 56.437, -2.946)),
        (56.435, -3.050, "Firth of Tay", (F, 56.437, -2.946)))),
    ("Cromarty Firth", 1800, (
        (57.683, -4.039, "Cromarty", (F, 57.683, -4.039)),)),
    ("Inverness", 1800, (
        (57.495, -4.225, "Inverness", (F, 57.491, -4.263)),
        (57.491, -4.263, "Clachnaharry", (F, 57.491, -4.263)),
        (57.495, -4.330, "Beauly Firth", (F, 57.491, -4.263)))),
    ("Stromness", 1500, (
        (58.962, -3.297, "Stromness", (F, 58.962, -3.297)),)),
    ("Loch Linnhe", 3000, (
        (56.720, -5.240, "Corran", (F, 56.842, -5.124)),
        (56.780, -5.170, "Upper Loch Linnhe", (F, 56.842, -5.124)),
        (56.842, -5.124, "Corpach", (F, 56.842, -5.124)),
        (56.850, -5.250, "Loch Eil", (F, 56.842, -5.124)))),
    ("Clyde", 1200, (
        (55.940, -4.600, "Port Glasgow and Dumbarton",
         ("sea", 55.955, -4.75)),
        (55.925, -4.480, "Bowling", None),
        (55.885, -4.383, "Renfrew", (F, 55.885, -4.383)),
        (55.862, -4.300, "Glasgow", (F, 55.885, -4.383)))),
    ("Black Cart", 900, (
        (55.881, -4.409, "Inchinnan", (F, 55.885, -4.383)),)),
    ("Islay, Port Ellen", 2500, (
        (55.630, -6.190, "Port Ellen", ("waves", PORT_ELLEN)),
        )),
    ("Belfast Lough", 2500, (
        (54.675, -5.670, "Bangor", (F, 54.665, -5.670)),
        (54.690, -5.760, "Belfast Lough", (F, 54.665, -5.670)),
        (54.655, -5.860, "Belfast Lough", (F, 54.665, -5.670)),
        (54.610, -5.905, "Belfast", (F, 54.665, -5.670)))),
    ("Lune", 800, (
        (53.998, -2.852, "Glasson Dock", (F, 53.999, -2.848)),)),
    ("Wyre", 900, (
        (53.927, -3.005, "Fleetwood", (U, 53.927, -3.005)),
        (53.900, -2.985, "River Wyre", (U, 53.927, -3.005)))),
    ("Mersey", 1200, (
        (53.450, -3.018, "Liverpool", (F, 53.450, -3.018)),
        (53.391, -2.990, "Liverpool Marina", (F, 53.450, -3.018)),
        (53.355, -2.935, "Garston", (F, 53.450, -3.018)))),
    ("Conwy", 1200, (
        (53.305, -3.840, "Conwy Bay", (F, 53.332, -3.825)),
        (53.287, -3.830, "Conwy", (F, 53.332, -3.825)))),
    ("Menai Strait", 1000, (
        (53.120, -4.325, "Abermenai", ("sea", 53.11, -4.37)),
        (53.142, -4.278, "Caernarfon", None),
        (53.188, -4.210, "Port Dinorwic", None),
        (53.222, -4.163, "Menai Bridge", None),
        (53.262, -4.085, "Beaumaris", ("sea", 53.29, -4.05)))),
    ("Mawddach", 1500, (
        (52.720, -4.050, "Barmouth", (F, 52.719, -4.045, "sea")),)),
    ("Pensarn", 1200, (
        (52.829, -4.118, "Pensarn", ("sea", 52.81, -4.17)),)),
    ("Aberystwyth", 700, (
        (52.410, -4.088, "Aberystwyth", ("sea", 52.41, -4.12)),)),
    ("Teifi", 900, (
        (52.110, -4.695, "Cardigan", ("sea", 52.13, -4.71)),
        (52.095, -4.675, "Cardigan", ("sea", 52.13, -4.71)))),
    ("Milford Haven", 1800, (
        (51.705, -5.045, "Milford Haven", (F, 51.707, -5.052)),
        (51.700, -4.960, "Milford Haven", (F, 51.707, -5.052)),
        (51.712, -4.940, "Neyland", (F, 51.707, -5.052)),
        (51.740, -4.900, "Lawrenny", (F, 51.707, -5.052)))),
    ("Neath", 1200, (
        (51.625, -3.835, "Neath", ("sea", 51.60, -3.88)),)),
    ("Porthcawl to Kenfig", 900, (
        (51.551, -3.736, "Kenfig", ("sea", 51.55, -3.78)),)),
    ("Cardiff", 1200, (
        (51.449, -3.180, "Penarth and Cardiff", ("sea", 51.44, -3.15)),)),
    ("Severn", 1200, (
        (51.631, -2.590, "Oldbury", (D, 51.631, -2.575)),
        (51.711, -2.500, "Lydney", None),
        (51.717, -2.483, "Sharpness", (F, 51.717, -2.483)))),
    ("Avon, Bristol", 900, (
        (51.503, -2.715, "Avonmouth", (F, 51.503, -2.699)),
        (51.481, -2.680, "Pill", None),
        (51.447, -2.622, "Bristol", (D, 51.446, -2.617)))),
    ("Parrett", 1000, (
        (51.215, -3.010, "Burnham-on-Sea", ("sea", 51.23, -3.04)),
        (51.162, -2.990, "Dunball", (D, 51.162, -2.990)),
        (51.130, -3.003, "Bridgwater", (F, 51.130, -3.002)))),
    ("Taw and Torridge", 1200, (
        (51.070, -4.225, "Bideford Bar", ("sea", 51.07, -4.30)),
        (51.055, -4.190, "Appledore", None),
        (51.021, -4.203, "Bideford", (F, 51.021, -4.203)))),
    ("Taw", 1000, (
        (51.070, -4.225, "Bideford Bar", ("sea", 51.07, -4.30)),
        (51.080, -4.140, "River Taw", None),
        (51.080, -4.065, "Barnstaple", (F, 51.080, -4.065)))),
    ("Camel", 1000, (
        (50.545, -4.937, "Padstow", (U, 50.542, -4.937)),
        (50.525, -4.880, "River Camel", None),
        (50.517, -4.835, "Wadebridge", (F, 50.517, -4.835)))),
    ("Helford", 1000, (
        (50.093, -5.105, "Helford River", ("sea", 50.10, -5.06)),
        (50.090, -5.135, "Helford River", ("sea", 50.10, -5.06)))),
    ("Fal", 1400, (
        (50.155, -5.050, "Falmouth", ("sea", 50.15, -5.04)),
        (50.180, -5.045, "Mylor", None),
        (50.252, -5.041, "Truro", (F, 50.252, -5.041)),
        (50.262, -5.048, "Truro", (F, 50.252, -5.041)))),
    ("Penryn", 900, (
        (50.164, -5.084, "Penryn River", ("sea", 50.15, -5.04)),)),
    ("Fowey", 900, (
        (50.336, -4.634, "Fowey", (F, 50.336, -4.634)),
        (50.360, -4.635, "Fowey", (F, 50.336, -4.634)))),
    ("Tamar", 1500, (
        (50.368, -4.185, "Plymouth, Hamoaze", (F, 50.368, -4.185)),
        (50.400, -4.205, "Saltash", (F, 50.368, -4.185)),
        (50.445, -4.205, "River Tamar", (F, 50.368, -4.185)))),
    ("Lynher", 1200, (
        (50.390, -4.235, "River Lynher", (F, 50.368, -4.185)),
        (50.388, -4.300, "River Lynher", (F, 50.368, -4.185)))),
    ("Plym", 1700, (
        (50.368, -4.112, "River Plym", (F, 50.368, -4.185)),)),
    ("Kingsbridge Estuary", 900, (
        (50.235, -3.768, "Salcombe", (U, 50.235, -3.768)),
        (50.277, -3.772, "Kingsbridge", (U, 50.277, -3.772)))),
    ("Dart", 1000, (
        (50.351, -3.577, "Dartmouth", (F, 50.351, -3.577)),
        (50.395, -3.590, "Dittisham", None),
        (50.429, -3.681, "Totnes", (F, 50.429, -3.681)))),
    ("Tor Bay", 1800, (
        (50.458, -3.525, "Torquay", (F, 50.458, -3.525)),
        (50.430, -3.540, "Paignton", (F, 50.458, -3.525)),
        (50.402, -3.510, "Brixham", (F, 50.458, -3.525)))),
    ("Teign", 800, (
        (50.544, -3.499, "Teignmouth", (F, 50.544, -3.499, "sea")),
        (50.541, -3.551, "Coombe Cellars", (U, 50.541, -3.551)))),
    ("Exe", 1200, (
        (50.617, -3.424, "Exmouth", (F, 50.617, -3.424)),
        (50.648, -3.440, "Lympstone", (U, 50.648, -3.432)),
        (50.680, -3.465, "Topsham", (U, 50.680, -3.465)))),
    ("Poole Harbour", 1500, (
        (50.690, -1.950, "Poole Harbour, Sandbanks",
         ("sea", 50.67, -1.92)),
        (50.700, -1.980, "Poole Harbour", None),
        (50.717, -1.990, "Poole", (F, 50.717, -1.99, "sea")),
        (50.725, -2.010, "Holes Bay", (F, 50.717, -1.99, "sea")))),
    ("Poole, Parkstone", 1500, (
        (50.707, -1.957, "Poole, Parkstone", (F, 50.717, -1.99, "sea")),)),
    ("Poole Harbour, west", 1500, (
        (50.695, -2.020, "Poole Harbour, west", (F, 50.717, -1.99, "sea")),
        (50.690, -2.060, "Wareham Channel", (F, 50.717, -1.99, "sea")))),
    ("Wareham", 900, (
        (50.684, -2.095, "Wareham", (F, 50.684, -2.109)),)),
    ("Christchurch Harbour", 800, (
        (50.730, -1.773, "Christchurch Harbour", (F, 50.730, -1.773)),
        (50.727, -1.760, "Christchurch Harbour", (F, 50.730, -1.773)))),
    ("Beaulieu River", 900, (
        (50.790, -1.410, "Beaulieu River", (U, 50.819, -1.451)),
        (50.819, -1.451, "Beaulieu", (U, 50.819, -1.451)))),
    ("Medina", 700, (
        (50.750, -1.290, "Cowes", (F, 50.763, -1.297)),
        (50.725, -1.280, "Island Harbour", None),
        (50.702, -1.292, "Newport, Isle of Wight", (U, 50.702, -1.292)))),
    ("Southampton", 1200, (
        (50.895, -1.395, "Southampton", (F, 50.890, -1.388)),
        (50.925, -1.380, "River Itchen", (F, 50.890, -1.388)),
        (50.940, -1.380, "River Itchen", (F, 50.890, -1.388)))),
    ("Hythe", 900, (
        (50.874, -1.401, "Hythe", (F, 50.890, -1.388)),)),
    ("Test", 1000, (
        (50.905, -1.440, "Southampton Docks", (F, 50.890, -1.388)),
        (50.911, -1.482, "Eling", (U, 50.911, -1.482)))),
    ("Hamble", 900, (
        (50.849, -1.307, "Hamble", (F, 50.849, -1.307)),
        (50.885, -1.300, "Bursledon", (F, 50.849, -1.307)))),
    ("Portsmouth Harbour", 1300, (
        (50.800, -1.112, "Portsmouth", (F, 50.802, -1.111)),
        (50.830, -1.120, "Portsmouth Harbour", (F, 50.802, -1.111)),
        (50.843, -1.105, "Port Solent", (F, 50.802, -1.111)))),
    ("Chichester Harbour", 1500, (
        (50.790, -0.935, "Chichester Harbour", ("sea", 50.77, -0.94)),
        (50.830, -0.955, "Emsworth", ("sea", 50.77, -0.94)),
        (50.843, -0.935, "Emsworth", ("sea", 50.77, -0.94)))),
    ("Chichester Channel", 1300, (
        (50.815, -0.875, "Bosham and Itchenor", ("sea", 50.77, -0.94)),
        (50.803, -0.822, "Chichester Marina", ("sea", 50.77, -0.94)))),
    ("Arun", 900, (
        (50.807, -0.544, "Littlehampton", (F, 50.807, -0.544)),
        (50.854, -0.553, "Arundel", (F, 50.854, -0.553)))),
    ("Sovereign Harbour", 800, (
        (50.793, 0.326, "Sovereign Harbour", (F, 50.791, 0.328)),)),
    ("Rother", 900, (
        (50.945, 0.740, "Rye Harbour", (U, 50.947, 0.735)),
        (50.952, 0.735, "Rye", (U, 50.947, 0.735)))),
    ("Stour, Sandwich", 900, (
        (51.278, 1.348, "Sandwich", (F, 51.275, 1.343)),)),
    ("Holy Loch and Rhu", 1500, (
        (55.985, -4.945, "Holy Loch", ("sea", 55.98, -4.91)),
        (56.020, -4.795, "Rhu", ("sea", 56.0, -4.79)))),
    ("Kyles of Bute", 1200, (
        (55.910, -5.224, "Tighnabruaich", ("sea", 55.88, -5.23)),)),
    ("Loch Craignish", 1500, (
        (56.175, -5.540, "Ardfern", ("sea", 56.15, -5.57)),)),
    ("Oban", 1500, (
        (56.414, -5.479, "Oban", (F, 56.412, -5.481)),)),
    ("Castlebay", 1200, (
        (56.954, -7.491, "Castlebay", ("sea", 56.93, -7.49)),)),
    ("Lochboisdale", 1500, (
        (57.150, -7.300, "Lochboisdale", ("sea", 57.15, -7.26)),)),
    ("Portree", 1500, (
        (57.411, -6.185, "Portree", ("sea", 57.41, -6.14)),)),
    ("Kallin", 1200, (
        (57.482, -7.204, "Kallin", ("sea", 57.48, -7.16)),)),
    ("Lochmaddy", 1500, (
        (57.597, -7.157, "Lochmaddy", ("sea", 57.60, -7.11)),)),
    ("Gairloch", 1200, (
        (57.711, -5.684, "Gairloch", ("sea", 57.72, -5.74)),)),
    ("Stornoway", 1500, (
        (58.207, -6.387, "Stornoway", ("sea", 58.19, -6.37)),)),
    ("Shetland, Skeld", 1000, (
        (60.185, -1.438, "Skeld", ("sea", 60.17, -1.45)),)),
    ("Shetland, Scalloway", 1000, (
        (60.137, -1.275, "Scalloway", ("sea", 60.12, -1.30)),)),
    ("Shetland, Lerwick north", 900, (
        (60.169, -1.163, "Lerwick", (F, 60.154, -1.140)),)),
    ("Shetland, Voe and Brae", 1200, (
        (60.392, -1.365, "Brae", ("sea", 60.36, -1.40)),
        (60.379, -1.387, "Brae", ("sea", 60.36, -1.40)))),
    ("Shetland, Aith", 1200, (
        (60.290, -1.380, "Aith", ("sea", 60.33, -1.42)),)),
    ("Bann", 900, (
        (55.165, -6.770, "River Bann", ("sea", 55.18, -6.78)),
        (55.140, -6.680, "Coleraine", ("sea", 55.18, -6.78)))),
    ("Foyle", 1500, (
        (55.050, -7.250, "Culmore", ("sea", 55.10, -7.10)),
        (55.000, -7.310, "Londonderry", ("sea", 55.10, -7.10)))),
)
