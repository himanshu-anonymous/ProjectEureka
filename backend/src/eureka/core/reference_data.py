"""
EUREKA reference data: single source of truth for the seed SQL, the verifier, and tests.

Division model: the 9 DGIPR divisional information offices (NOT the 6 revenue divisions
mentioned in ARCHITECTURE.md). Akola and Chandrapur were missing from the requested
list and are placed in Amravati and Nagpur respectively (36 districts total).

District codes MH-01..MH-36 are assigned in division order below. Only Thane (MH-04)
coincides with the codes used as examples in the existing docs.
"""

import re
from typing import Any, Dict, Sequence, Set

from eureka.core.exceptions import DataValidationError

EXPECTED_DISTRICT_COUNT: int = 36

# (division_code, name_en, name_mr, hq_district_code, sheet_label_mr or None)
DIVISIONS = [
    ("DIV-MUM", "Mumbai",                    "मुंबई विभाग",                  "MH-01", None),
    ("DIV-KON", "Konkan",                    "कोकण विभाग",                   "MH-04", "विभागीय माहिती कार्यालय कोकण"),
    ("DIV-PUN", "Pune",                      "पुणे विभाग",                   "MH-07", "पुणे विभागीय माहिती कार्यालय"),
    ("DIV-KOL", "Kolhapur",                  "कोल्हापूर विभाग",              "MH-10", "कोल्हापूर विभागीय माहिती कार्यालय"),
    ("DIV-LAT", "Latur",                     "लातूर विभाग",                  "MH-13", "लातूर विभागीय माहिती कार्यालय"),
    ("DIV-CSN", "Chhatrapati Sambhajinagar", "छत्रपती संभाजीनगर विभाग",       "MH-17", "छत्रपती संभाजीनगर विभागीय माहिती कार्यालय"),
    ("DIV-NSK", "Nashik",                    "नाशिक विभाग",                  "MH-21", "नाशिक विभागीय माहिती कार्यालय"),
    ("DIV-AMT", "Amravati",                  "अमरावती विभाग",                "MH-26", "आमरावती विभागीय माहिती कार्यालय"),
    ("DIV-NGP", "Nagpur",                    "नागपूर विभाग",                 "MH-31", "नागपूर विभागीय माहिती कार्यालय"),
]

# (district_code, division_code, name_en, name_mr, former_name_en)
DISTRICTS = [
    ("MH-01","DIV-MUM","Mumbai City","मुंबई शहर",None),
    ("MH-02","DIV-MUM","Mumbai Suburban","मुंबई उपनगर",None),
    ("MH-03","DIV-KON","Palghar","पालघर",None),
    ("MH-04","DIV-KON","Thane","ठाणे",None),
    ("MH-05","DIV-KON","Raigad","रायगड",None),
    ("MH-06","DIV-KON","Ratnagiri","रत्नागिरी",None),
    ("MH-07","DIV-PUN","Pune","पुणे",None),
    ("MH-08","DIV-PUN","Satara","सातारा",None),
    ("MH-09","DIV-PUN","Solapur","सोलापूर",None),
    ("MH-10","DIV-KOL","Kolhapur","कोल्हापूर",None),
    ("MH-11","DIV-KOL","Sangli","सांगली",None),
    ("MH-12","DIV-KOL","Sindhudurg","सिंधुदुर्ग",None),
    ("MH-13","DIV-LAT","Latur","लातूर",None),
    ("MH-14","DIV-LAT","Dharashiv","धाराशिव","Osmanabad"),
    ("MH-15","DIV-LAT","Nanded","नांदेड",None),
    ("MH-16","DIV-LAT","Hingoli","हिंगोली",None),
    ("MH-17","DIV-CSN","Chhatrapati Sambhajinagar","छत्रपती संभाजीनगर","Aurangabad"),
    ("MH-18","DIV-CSN","Jalna","जालना",None),
    ("MH-19","DIV-CSN","Parbhani","परभणी",None),
    ("MH-20","DIV-CSN","Beed","बीड",None),
    ("MH-21","DIV-NSK","Nashik","नाशिक",None),
    ("MH-22","DIV-NSK","Jalgaon","जळगाव",None),
    ("MH-23","DIV-NSK","Dhule","धुळे",None),
    ("MH-24","DIV-NSK","Nandurbar","नंदुरबार",None),
    ("MH-25","DIV-NSK","Ahilyanagar","अहिल्यानगर","Ahmednagar"),
    ("MH-26","DIV-AMT","Amravati","अमरावती",None),
    ("MH-27","DIV-AMT","Buldhana","बुलढाणा",None),
    ("MH-28","DIV-AMT","Washim","वाशिम",None),
    ("MH-29","DIV-AMT","Yavatmal","यवतमाळ",None),
    ("MH-30","DIV-AMT","Akola","अकोला",None),
    ("MH-31","DIV-NGP","Nagpur","नागपूर",None),
    ("MH-32","DIV-NGP","Wardha","वर्धा",None),
    ("MH-33","DIV-NGP","Bhandara","भंडारा",None),
    ("MH-34","DIV-NGP","Gondia","गोंदिया",None),
    ("MH-35","DIV-NGP","Gadchiroli","गडचिरोली",None),
    ("MH-36","DIV-NGP","Chandrapur","चंद्रपूर",None),
]

# Spellings found in the govt sheet (col A) + common alternates -> district_code.
# Used by the ETL to resolve office rows; trailing spaces are stripped before lookup.
DISTRICT_ALIASES = [
    ("रायगड (अलिबाग)","MH-05","mr","govt_sheet"),
    ("सातार","MH-08","mr","govt_sheet"),
    ("सिंद्धुदूर्ग","MH-12","mr","govt_sheet"),
    ("आहिल्यानगर","MH-25","mr","govt_sheet"),
    ("नंदूरबार","MH-24","mr","govt_sheet"),
    ("आमरावती","MH-26","mr","govt_sheet"),
    ("आकोला","MH-30","mr","govt_sheet"),
    ("Ahmednagar","MH-25","en","former_name"),
    ("Ahmadnagar","MH-25","en","variant"),
    ("Aurangabad","MH-17","en","former_name"),
    ("Osmanabad","MH-14","en","former_name"),
    ("Buldana","MH-27","en","variant"),
    ("Gondiya","MH-34","en","variant"),
    ("Bombay City","MH-01","en","variant"),
    ("Mumbai","MH-01","en","variant"),
    ("Alibag","MH-05","en","variant"),
    ("Sholapur","MH-09","en","variant"),
    ("शोलापुर","MH-09","hi","variant"),
    ("Nasik","MH-21","en","variant"),
]

# Land borders (undirected). Curated from general geographic knowledge, NOT from a GIS
# boundary file: every row is loaded with verified=false and must be checked against
# official district boundary data before being used for contagion modelling.
BORDERS = [
    ("MH-01","MH-02"),
    ("MH-02","MH-04"),
    ("MH-03","MH-04"),("MH-03","MH-21"),
    ("MH-04","MH-05"),("MH-04","MH-21"),("MH-04","MH-25"),("MH-04","MH-07"),
    ("MH-05","MH-07"),("MH-05","MH-08"),("MH-05","MH-06"),
    ("MH-06","MH-08"),("MH-06","MH-10"),("MH-06","MH-12"),("MH-06","MH-11"),
    ("MH-07","MH-08"),("MH-07","MH-09"),("MH-07","MH-25"),
    ("MH-08","MH-09"),("MH-08","MH-11"),
    ("MH-09","MH-11"),("MH-09","MH-25"),("MH-09","MH-20"),("MH-09","MH-14"),
    ("MH-10","MH-11"),("MH-10","MH-12"),
    ("MH-13","MH-20"),("MH-13","MH-14"),("MH-13","MH-19"),("MH-13","MH-15"),
    ("MH-14","MH-20"),
    ("MH-15","MH-19"),("MH-15","MH-16"),("MH-15","MH-29"),
    ("MH-16","MH-19"),("MH-16","MH-28"),("MH-16","MH-29"),
    ("MH-17","MH-18"),("MH-17","MH-20"),("MH-17","MH-21"),("MH-17","MH-22"),("MH-17","MH-25"),
    ("MH-18","MH-19"),("MH-18","MH-20"),("MH-18","MH-22"),("MH-18","MH-27"),
    ("MH-19","MH-20"),
    ("MH-20","MH-25"),
    ("MH-21","MH-22"),("MH-21","MH-23"),("MH-21","MH-25"),
    ("MH-22","MH-23"),("MH-22","MH-27"),
    ("MH-23","MH-24"),
    ("MH-26","MH-28"),("MH-26","MH-29"),("MH-26","MH-30"),("MH-26","MH-31"),("MH-26","MH-32"),
    ("MH-27","MH-28"),("MH-27","MH-30"),
    ("MH-28","MH-29"),("MH-28","MH-30"),
    ("MH-29","MH-32"),("MH-29","MH-36"),
    ("MH-31","MH-32"),("MH-31","MH-33"),("MH-31","MH-36"),
    ("MH-32","MH-36"),
    ("MH-33","MH-34"),("MH-33","MH-36"),
    ("MH-34","MH-35"),
    ("MH-35","MH-36"),
]

# (department_code, name_en, name_mr) - name_mr is filled from the sheet headers below.
DEPARTMENT_CODES_EN = {
    "DEPT-HOME":"Home Department","DEPT-REV":"Revenue and Forest Department","DEPT-FIN":"Finance Department",
    "DEPT-AGRI":"Agriculture Department","DEPT-RDPR":"Rural Development and Panchayat Raj Department",
    "DEPT-UD":"Urban Development Department","DEPT-PWD":"Public Works Department","DEPT-PH":"Public Health Department",
    "DEPT-MEDED":"Medical Education and Drugs Department","DEPT-SES":"School Education and Sports Department",
    "DEPT-HTE":"Higher and Technical Education Department","DEPT-IND":"Industries Department","DEPT-ENERGY":"Energy Department",
    "DEPT-WR":"Water Resources Department","DEPT-WCD":"Women and Child Development Department",
    "DEPT-SJSA":"Social Justice and Special Assistance Department","DEPT-LAB":"Labour Department",
    "DEPT-ENV":"Environment Department","DEPT-LJ":"Law and Judiciary Department","DEPT-IT":"Information Technology Department",
    "DEPT-AHDF":"Animal Husbandry, Dairy Development and Fisheries Department",
}

ROLES = ["ROLE_STATE_ADMIN","ROLE_CABINET_OBSERVER","ROLE_DIVISION_HEAD","ROLE_DISTRICT_COLLECTOR","ROLE_DIO_DESK"]

# ---- 51 reporting parameters (generated from the sheet headers; do not retype Marathi) ----
PARAMETERS = [{'param_code': 'P01',
  'sheet_column_index': 1,
  'name_mr': 'राष्ट्रपती कार्यालय कार्यक्रम',
  'name_en': "President's Office - programmes",
  'param_group': 'CONSTITUTIONAL_OFFICES',
  'value_kind': 'ITEM_LIST',
  'applies_to': 'BOTH',
  'department_code': None,
  'social_platform': None,
  'feeds_volume': True,
  'feeds_sentiment': True,
  'display_order': 1},
 {'param_code': 'P02',
  'sheet_column_index': 2,
  'name_mr': 'राष्ट्रपती कार्यक्रम प्रसिद्धी अहवाल',
  'name_en': "President's programmes - publicity report",
  'param_group': 'CONSTITUTIONAL_OFFICES',
  'value_kind': 'ITEM_LIST',
  'applies_to': 'BOTH',
  'department_code': None,
  'social_platform': None,
  'feeds_volume': True,
  'feeds_sentiment': True,
  'display_order': 2},
 {'param_code': 'P03',
  'sheet_column_index': 3,
  'name_mr': 'पंतप्रधान कार्यालय कार्यक्रम',
  'name_en': "Prime Minister's Office - programmes",
  'param_group': 'CONSTITUTIONAL_OFFICES',
  'value_kind': 'ITEM_LIST',
  'applies_to': 'BOTH',
  'department_code': None,
  'social_platform': None,
  'feeds_volume': True,
  'feeds_sentiment': True,
  'display_order': 3},
 {'param_code': 'P04',
  'sheet_column_index': 4,
  'name_mr': 'पंतप्रधान कार्यक्रम प्रसिद्धी अहवाल',
  'name_en': "Prime Minister's programmes - publicity report",
  'param_group': 'CONSTITUTIONAL_OFFICES',
  'value_kind': 'ITEM_LIST',
  'applies_to': 'BOTH',
  'department_code': None,
  'social_platform': None,
  'feeds_volume': True,
  'feeds_sentiment': True,
  'display_order': 4},
 {'param_code': 'P05',
  'sheet_column_index': 5,
  'name_mr': 'राज्यपाल कार्यालय कार्यक्रम',
  'name_en': "Governor's Office - programmes",
  'param_group': 'CONSTITUTIONAL_OFFICES',
  'value_kind': 'ITEM_LIST',
  'applies_to': 'BOTH',
  'department_code': None,
  'social_platform': None,
  'feeds_volume': True,
  'feeds_sentiment': True,
  'display_order': 5},
 {'param_code': 'P06',
  'sheet_column_index': 6,
  'name_mr': 'राज्यपाल कार्यक्रम प्रसिद्धी अहवाल',
  'name_en': "Governor's programmes - publicity report",
  'param_group': 'CONSTITUTIONAL_OFFICES',
  'value_kind': 'ITEM_LIST',
  'applies_to': 'BOTH',
  'department_code': None,
  'social_platform': None,
  'feeds_volume': True,
  'feeds_sentiment': True,
  'display_order': 6},
 {'param_code': 'P07',
  'sheet_column_index': 7,
  'name_mr': 'मुख्यमंत्री कार्यालय कार्यक्रम',
  'name_en': "Chief Minister's Office - programmes",
  'param_group': 'CONSTITUTIONAL_OFFICES',
  'value_kind': 'ITEM_LIST',
  'applies_to': 'BOTH',
  'department_code': None,
  'social_platform': None,
  'feeds_volume': True,
  'feeds_sentiment': True,
  'display_order': 7},
 {'param_code': 'P08',
  'sheet_column_index': 8,
  'name_mr': 'मुख्यमंत्री कार्यक्रम प्रसिद्धी अहवाल',
  'name_en': "Chief Minister's programmes - publicity report",
  'param_group': 'CONSTITUTIONAL_OFFICES',
  'value_kind': 'ITEM_LIST',
  'applies_to': 'BOTH',
  'department_code': None,
  'social_platform': None,
  'feeds_volume': True,
  'feeds_sentiment': True,
  'display_order': 8},
 {'param_code': 'P09',
  'sheet_column_index': 9,
  'name_mr': 'मुख्यमंत्री यांचे सोशल मिडिया प्रसिद्धी अहवाल',
  'name_en': "Chief Minister's social media publicity report",
  'param_group': 'SOCIAL_MEDIA_REPORTS',
  'value_kind': 'SOCIAL_METRICS',
  'applies_to': 'BOTH',
  'department_code': None,
  'social_platform': None,
  'feeds_volume': True,
  'feeds_sentiment': False,
  'display_order': 9},
 {'param_code': 'P10',
  'sheet_column_index': 10,
  'name_mr': 'माहिती व जनसंपर्क विभागाचे सोशल मिडिया प्रसिद्धी अहवाल',
  'name_en': 'DGIPR social media publicity report',
  'param_group': 'SOCIAL_MEDIA_REPORTS',
  'value_kind': 'SOCIAL_METRICS',
  'applies_to': 'BOTH',
  'department_code': None,
  'social_platform': None,
  'feeds_volume': True,
  'feeds_sentiment': False,
  'display_order': 10},
 {'param_code': 'P11',
  'sheet_column_index': 11,
  'name_mr': 'विभागीय आयुक्त यांचे कार्यक्रम व प्रसिद्धी',
  'name_en': 'Divisional Commissioner - programmes and publicity',
  'param_group': 'DIVISIONAL_COMMISSIONER',
  'value_kind': 'ITEM_LIST',
  'applies_to': 'BOTH',
  'department_code': None,
  'social_platform': None,
  'feeds_volume': True,
  'feeds_sentiment': True,
  'display_order': 11},
 {'param_code': 'P12',
  'sheet_column_index': 12,
  'name_mr': 'केंद्र शासनाचे विशेष प्रसिद्धी उपक्रम',
  'name_en': 'Central Government special publicity initiatives',
  'param_group': 'SPECIAL_CAMPAIGNS',
  'value_kind': 'ITEM_LIST',
  'applies_to': 'BOTH',
  'department_code': None,
  'social_platform': None,
  'feeds_volume': True,
  'feeds_sentiment': True,
  'display_order': 12},
 {'param_code': 'P13',
  'sheet_column_index': 13,
  'name_mr': 'राज्य शासनाचे विशेष प्रसिद्धी उपक्रम',
  'name_en': 'State Government special publicity initiatives',
  'param_group': 'SPECIAL_CAMPAIGNS',
  'value_kind': 'ITEM_LIST',
  'applies_to': 'BOTH',
  'department_code': None,
  'social_platform': None,
  'feeds_volume': True,
  'feeds_sentiment': True,
  'display_order': 13},
 {'param_code': 'P14',
  'sheet_column_index': 14,
  'name_mr': 'विशेष अभियानाचे प्रसिद्धी कात्रण आणि लिंक',
  'name_en': 'Special campaign - press clippings and links',
  'param_group': 'SPECIAL_CAMPAIGNS',
  'value_kind': 'CLIPPING_LINKS',
  'applies_to': 'BOTH',
  'department_code': None,
  'social_platform': None,
  'feeds_volume': True,
  'feeds_sentiment': True,
  'display_order': 14},
 {'param_code': 'P15',
  'sheet_column_index': 15,
  'name_mr': 'माहिती व जनसंपर्क विभागाचे विशेष प्रसिद्धी क्रार्यक्रम व अभियान',
  'name_en': 'DGIPR special publicity programmes and campaigns',
  'param_group': 'SPECIAL_CAMPAIGNS',
  'value_kind': 'ITEM_LIST',
  'applies_to': 'BOTH',
  'department_code': None,
  'social_platform': None,
  'feeds_volume': True,
  'feeds_sentiment': True,
  'display_order': 15},
 {'param_code': 'P16',
  'sheet_column_index': 16,
  'name_mr': 'विशेष अभियानाची कात्रण व लिंक',
  'name_en': 'Special campaign - clippings and links (DGIPR)',
  'param_group': 'SPECIAL_CAMPAIGNS',
  'value_kind': 'CLIPPING_LINKS',
  'applies_to': 'BOTH',
  'department_code': None,
  'social_platform': None,
  'feeds_volume': True,
  'feeds_sentiment': True,
  'display_order': 16},
 {'param_code': 'P17',
  'sheet_column_index': 17,
  'name_mr': 'लोकराज्य आणि इतर शासकीय मासिक आणि पाक्षिकांसाठी साठी लेख',
  'name_en': 'Lokrajya and other govt monthly/fortnightly articles',
  'param_group': 'PUBLICATIONS_AND_MEDIA',
  'value_kind': 'ITEM_LIST',
  'applies_to': 'BOTH',
  'department_code': None,
  'social_platform': None,
  'feeds_volume': True,
  'feeds_sentiment': True,
  'display_order': 17},
 {'param_code': 'P18',
  'sheet_column_index': 18,
  'name_mr': 'विभागीय स्तरावरील जाहिरातीसंदर्भात माहिती',
  'name_en': 'Divisional-level advertisement information',
  'param_group': 'PUBLICATIONS_AND_MEDIA',
  'value_kind': 'ITEM_LIST',
  'applies_to': 'BOTH',
  'department_code': None,
  'social_platform': None,
  'feeds_volume': True,
  'feeds_sentiment': True,
  'display_order': 18},
 {'param_code': 'P19',
  'sheet_column_index': 19,
  'name_mr': 'दिलखुलास व जय महाराष्ट्र कार्यक्रमासाठीचे काम',
  'name_en': 'Dilkhulas and Jai Maharashtra programme work',
  'param_group': 'PUBLICATIONS_AND_MEDIA',
  'value_kind': 'ITEM_LIST',
  'applies_to': 'BOTH',
  'department_code': None,
  'social_platform': None,
  'feeds_volume': True,
  'feeds_sentiment': True,
  'display_order': 19},
 {'param_code': 'P20',
  'sheet_column_index': 20,
  'name_mr': 'विशेष फोटो व व्हिडिओ',
  'name_en': 'Special photos and videos',
  'param_group': 'PUBLICATIONS_AND_MEDIA',
  'value_kind': 'MEDIA_ASSETS',
  'applies_to': 'BOTH',
  'department_code': None,
  'social_platform': None,
  'feeds_volume': True,
  'feeds_sentiment': False,
  'display_order': 20},
 {'param_code': 'P21',
  'sheet_column_index': 21,
  'name_mr': 'गृह विभाग',
  'name_en': 'Home Department',
  'param_group': 'DEPARTMENT_PUBLICITY',
  'value_kind': 'ITEM_LIST',
  'applies_to': 'BOTH',
  'department_code': 'DEPT-HOME',
  'social_platform': None,
  'feeds_volume': True,
  'feeds_sentiment': True,
  'display_order': 21},
 {'param_code': 'P22',
  'sheet_column_index': 22,
  'name_mr': 'महसूल व वन विभाग',
  'name_en': 'Revenue and Forest Department',
  'param_group': 'DEPARTMENT_PUBLICITY',
  'value_kind': 'ITEM_LIST',
  'applies_to': 'BOTH',
  'department_code': 'DEPT-REV',
  'social_platform': None,
  'feeds_volume': True,
  'feeds_sentiment': True,
  'display_order': 22},
 {'param_code': 'P23',
  'sheet_column_index': 23,
  'name_mr': 'वित्त विभाग',
  'name_en': 'Finance Department',
  'param_group': 'DEPARTMENT_PUBLICITY',
  'value_kind': 'ITEM_LIST',
  'applies_to': 'BOTH',
  'department_code': 'DEPT-FIN',
  'social_platform': None,
  'feeds_volume': True,
  'feeds_sentiment': True,
  'display_order': 23},
 {'param_code': 'P24',
  'sheet_column_index': 24,
  'name_mr': 'कृषी विभाग',
  'name_en': 'Agriculture Department',
  'param_group': 'DEPARTMENT_PUBLICITY',
  'value_kind': 'ITEM_LIST',
  'applies_to': 'BOTH',
  'department_code': 'DEPT-AGRI',
  'social_platform': None,
  'feeds_volume': True,
  'feeds_sentiment': True,
  'display_order': 24},
 {'param_code': 'P25',
  'sheet_column_index': 25,
  'name_mr': 'ग्रामविकास व पंचायत राज विभाग',
  'name_en': 'Rural Development and Panchayat Raj Department',
  'param_group': 'DEPARTMENT_PUBLICITY',
  'value_kind': 'ITEM_LIST',
  'applies_to': 'BOTH',
  'department_code': 'DEPT-RDPR',
  'social_platform': None,
  'feeds_volume': True,
  'feeds_sentiment': True,
  'display_order': 25},
 {'param_code': 'P26',
  'sheet_column_index': 26,
  'name_mr': 'नगर विकास विभाग',
  'name_en': 'Urban Development Department',
  'param_group': 'DEPARTMENT_PUBLICITY',
  'value_kind': 'ITEM_LIST',
  'applies_to': 'BOTH',
  'department_code': 'DEPT-UD',
  'social_platform': None,
  'feeds_volume': True,
  'feeds_sentiment': True,
  'display_order': 26},
 {'param_code': 'P27',
  'sheet_column_index': 27,
  'name_mr': 'सार्वजनिक बांधकाम विभाग',
  'name_en': 'Public Works Department',
  'param_group': 'DEPARTMENT_PUBLICITY',
  'value_kind': 'ITEM_LIST',
  'applies_to': 'BOTH',
  'department_code': 'DEPT-PWD',
  'social_platform': None,
  'feeds_volume': True,
  'feeds_sentiment': True,
  'display_order': 27},
 {'param_code': 'P28',
  'sheet_column_index': 28,
  'name_mr': 'सार्वजनिक आरोग्य विभाग',
  'name_en': 'Public Health Department',
  'param_group': 'DEPARTMENT_PUBLICITY',
  'value_kind': 'ITEM_LIST',
  'applies_to': 'BOTH',
  'department_code': 'DEPT-PH',
  'social_platform': None,
  'feeds_volume': True,
  'feeds_sentiment': True,
  'display_order': 28},
 {'param_code': 'P29',
  'sheet_column_index': 29,
  'name_mr': 'वैद्यकीय शिक्षण व औषधी द्रव्ये विभाग',
  'name_en': 'Medical Education and Drugs Department',
  'param_group': 'DEPARTMENT_PUBLICITY',
  'value_kind': 'ITEM_LIST',
  'applies_to': 'BOTH',
  'department_code': 'DEPT-MEDED',
  'social_platform': None,
  'feeds_volume': True,
  'feeds_sentiment': True,
  'display_order': 29},
 {'param_code': 'P30',
  'sheet_column_index': 30,
  'name_mr': 'शालेय शिक्षण आणि क्रीडा विभाग',
  'name_en': 'School Education and Sports Department',
  'param_group': 'DEPARTMENT_PUBLICITY',
  'value_kind': 'ITEM_LIST',
  'applies_to': 'BOTH',
  'department_code': 'DEPT-SES',
  'social_platform': None,
  'feeds_volume': True,
  'feeds_sentiment': True,
  'display_order': 30},
 {'param_code': 'P31',
  'sheet_column_index': 31,
  'name_mr': 'उच्च व तंत्रशिक्षण विभाग',
  'name_en': 'Higher and Technical Education Department',
  'param_group': 'DEPARTMENT_PUBLICITY',
  'value_kind': 'ITEM_LIST',
  'applies_to': 'BOTH',
  'department_code': 'DEPT-HTE',
  'social_platform': None,
  'feeds_volume': True,
  'feeds_sentiment': True,
  'display_order': 31},
 {'param_code': 'P32',
  'sheet_column_index': 32,
  'name_mr': 'उद्योग विभाग',
  'name_en': 'Industries Department',
  'param_group': 'DEPARTMENT_PUBLICITY',
  'value_kind': 'ITEM_LIST',
  'applies_to': 'BOTH',
  'department_code': 'DEPT-IND',
  'social_platform': None,
  'feeds_volume': True,
  'feeds_sentiment': True,
  'display_order': 32},
 {'param_code': 'P33',
  'sheet_column_index': 33,
  'name_mr': 'ऊर्जा विभाग',
  'name_en': 'Energy Department',
  'param_group': 'DEPARTMENT_PUBLICITY',
  'value_kind': 'ITEM_LIST',
  'applies_to': 'BOTH',
  'department_code': 'DEPT-ENERGY',
  'social_platform': None,
  'feeds_volume': True,
  'feeds_sentiment': True,
  'display_order': 33},
 {'param_code': 'P34',
  'sheet_column_index': 34,
  'name_mr': 'जलसंपदा विभाग',
  'name_en': 'Water Resources Department',
  'param_group': 'DEPARTMENT_PUBLICITY',
  'value_kind': 'ITEM_LIST',
  'applies_to': 'BOTH',
  'department_code': 'DEPT-WR',
  'social_platform': None,
  'feeds_volume': True,
  'feeds_sentiment': True,
  'display_order': 34},
 {'param_code': 'P35',
  'sheet_column_index': 35,
  'name_mr': 'महिला व बालविकास विभाग',
  'name_en': 'Women and Child Development Department',
  'param_group': 'DEPARTMENT_PUBLICITY',
  'value_kind': 'ITEM_LIST',
  'applies_to': 'BOTH',
  'department_code': 'DEPT-WCD',
  'social_platform': None,
  'feeds_volume': True,
  'feeds_sentiment': True,
  'display_order': 35},
 {'param_code': 'P36',
  'sheet_column_index': 36,
  'name_mr': 'सामाजिक न्याय व विशेष सहाय्य विभाग',
  'name_en': 'Social Justice and Special Assistance Department',
  'param_group': 'DEPARTMENT_PUBLICITY',
  'value_kind': 'ITEM_LIST',
  'applies_to': 'BOTH',
  'department_code': 'DEPT-SJSA',
  'social_platform': None,
  'feeds_volume': True,
  'feeds_sentiment': True,
  'display_order': 36},
 {'param_code': 'P37',
  'sheet_column_index': 37,
  'name_mr': 'कामगार विभाग',
  'name_en': 'Labour Department',
  'param_group': 'DEPARTMENT_PUBLICITY',
  'value_kind': 'ITEM_LIST',
  'applies_to': 'BOTH',
  'department_code': 'DEPT-LAB',
  'social_platform': None,
  'feeds_volume': True,
  'feeds_sentiment': True,
  'display_order': 37},
 {'param_code': 'P38',
  'sheet_column_index': 38,
  'name_mr': 'पर्यावरण विभाग',
  'name_en': 'Environment Department',
  'param_group': 'DEPARTMENT_PUBLICITY',
  'value_kind': 'ITEM_LIST',
  'applies_to': 'BOTH',
  'department_code': 'DEPT-ENV',
  'social_platform': None,
  'feeds_volume': True,
  'feeds_sentiment': True,
  'display_order': 38},
 {'param_code': 'P39',
  'sheet_column_index': 39,
  'name_mr': 'विधी व न्याय विभाग',
  'name_en': 'Law and Judiciary Department',
  'param_group': 'DEPARTMENT_PUBLICITY',
  'value_kind': 'ITEM_LIST',
  'applies_to': 'BOTH',
  'department_code': 'DEPT-LJ',
  'social_platform': None,
  'feeds_volume': True,
  'feeds_sentiment': True,
  'display_order': 39},
 {'param_code': 'P40',
  'sheet_column_index': 40,
  'name_mr': 'माहिती तंत्रज्ञान विभाग',
  'name_en': 'Information Technology Department',
  'param_group': 'DEPARTMENT_PUBLICITY',
  'value_kind': 'ITEM_LIST',
  'applies_to': 'BOTH',
  'department_code': 'DEPT-IT',
  'social_platform': None,
  'feeds_volume': True,
  'feeds_sentiment': True,
  'display_order': 40},
 {'param_code': 'P41',
  'sheet_column_index': 41,
  'name_mr': 'पशुसंवर्धन, दुग्धव्यवसाय विकास व मत्स्यव्यवसाय विभाग',
  'name_en': 'Animal Husbandry, Dairy Development and Fisheries Department',
  'param_group': 'DEPARTMENT_PUBLICITY',
  'value_kind': 'ITEM_LIST',
  'applies_to': 'BOTH',
  'department_code': 'DEPT-AHDF',
  'social_platform': None,
  'feeds_volume': True,
  'feeds_sentiment': True,
  'display_order': 41},
 {'param_code': 'P42',
  'sheet_column_index': 42,
  'name_mr': 'पत्रकारांसाठी अधिस्वीकृती संदर्भातील अहवाल',
  'name_en': 'Journalist accreditation report',
  'param_group': 'JOURNALIST_WELFARE',
  'value_kind': 'ITEM_LIST',
  'applies_to': 'BOTH',
  'department_code': None,
  'social_platform': None,
  'feeds_volume': True,
  'feeds_sentiment': True,
  'display_order': 42},
 {'param_code': 'P43',
  'sheet_column_index': 43,
  'name_mr': 'उत्कृष्ट पत्रकार पुरस्कार संदर्भातील अहवाल',
  'name_en': 'Best journalist award report',
  'param_group': 'JOURNALIST_WELFARE',
  'value_kind': 'ITEM_LIST',
  'applies_to': 'BOTH',
  'department_code': None,
  'social_platform': None,
  'feeds_volume': True,
  'feeds_sentiment': True,
  'display_order': 43},
 {'param_code': 'P44',
  'sheet_column_index': 44,
  'name_mr': 'पत्रकारांसाठी कल्याण निधी व सन्मान निधी अहवाल',
  'name_en': 'Journalist welfare fund and honour fund report',
  'param_group': 'JOURNALIST_WELFARE',
  'value_kind': 'ITEM_LIST',
  'applies_to': 'BOTH',
  'department_code': None,
  'social_platform': None,
  'feeds_volume': True,
  'feeds_sentiment': True,
  'display_order': 44},
 {'param_code': 'P45',
  'sheet_column_index': 45,
  'name_mr': 'विभागीय माहिती कार्यालय यांचे सोशल मिडिया प्रसिद्धी अहवाल',
  'name_en': 'Divisional information office social media report',
  'param_group': 'SOCIAL_MEDIA_REPORTS',
  'value_kind': 'SOCIAL_METRICS',
  'applies_to': 'DIVISION',
  'department_code': None,
  'social_platform': None,
  'feeds_volume': True,
  'feeds_sentiment': False,
  'display_order': 45},
 {'param_code': 'P46',
  'sheet_column_index': 46,
  'name_mr': 'जिल्हा माहिती कार्यालय सोशल मिडिया अहवाल',
  'name_en': 'District information office social media report',
  'param_group': 'SOCIAL_MEDIA_REPORTS',
  'value_kind': 'SOCIAL_METRICS',
  'applies_to': 'DISTRICT',
  'department_code': None,
  'social_platform': None,
  'feeds_volume': True,
  'feeds_sentiment': False,
  'display_order': 46},
 {'param_code': 'P47',
  'sheet_column_index': 47,
  'name_mr': 'फेसबुक',
  'name_en': 'Facebook',
  'param_group': 'PLATFORM_METRICS',
  'value_kind': 'SOCIAL_METRICS',
  'applies_to': 'BOTH',
  'department_code': None,
  'social_platform': 'facebook',
  'feeds_volume': True,
  'feeds_sentiment': False,
  'display_order': 47},
 {'param_code': 'P48',
  'sheet_column_index': 48,
  'name_mr': 'इंस्टाग्राम',
  'name_en': 'Instagram',
  'param_group': 'PLATFORM_METRICS',
  'value_kind': 'SOCIAL_METRICS',
  'applies_to': 'BOTH',
  'department_code': None,
  'social_platform': 'instagram',
  'feeds_volume': True,
  'feeds_sentiment': False,
  'display_order': 48},
 {'param_code': 'P49',
  'sheet_column_index': 49,
  'name_mr': 'यु-ट्युब',
  'name_en': 'YouTube',
  'param_group': 'PLATFORM_METRICS',
  'value_kind': 'SOCIAL_METRICS',
  'applies_to': 'BOTH',
  'department_code': None,
  'social_platform': 'youtube',
  'feeds_volume': True,
  'feeds_sentiment': False,
  'display_order': 49},
 {'param_code': 'P50',
  'sheet_column_index': 50,
  'name_mr': 'एक्स/ ट्विटर',
  'name_en': 'X / Twitter',
  'param_group': 'PLATFORM_METRICS',
  'value_kind': 'SOCIAL_METRICS',
  'applies_to': 'BOTH',
  'department_code': None,
  'social_platform': 'x',
  'feeds_volume': True,
  'feeds_sentiment': False,
  'display_order': 50},
 {'param_code': 'P51',
  'sheet_column_index': 51,
  'name_mr': 'पब्लिक अॅप',
  'name_en': 'Public App',
  'param_group': 'PLATFORM_METRICS',
  'value_kind': 'SOCIAL_METRICS',
  'applies_to': 'BOTH',
  'department_code': None,
  'social_platform': 'public_app',
  'feeds_volume': True,
  'feeds_sentiment': False,
  'display_order': 51}]

DEPARTMENTS = [
    (p["department_code"], DEPARTMENT_CODES_EN[p["department_code"]],
     p["name_mr"], p["display_order"] - 20)
    for p in PARAMETERS if p["department_code"]
]

# 45 Information Offices: 9 Divisional + 36 District
OFFICES = []
for code, en, mr, hq, sheet_label in DIVISIONS:
    short = code[4:]
    base_mr = mr.replace(" विभाग", "")
    OFFICES.append({
        "office_code": f"OFF-DIV-{short}",
        "office_level": "DIVISION",
        "division_code": code,
        "district_code": None,
        "name_en": f"Divisional Information Office, {en}",
        "name_mr": f"विभागीय माहिती कार्यालय {base_mr}",
        "sheet_label_mr": sheet_label,
        "in_source_sheet": sheet_label is not None,
    })

for c, d, en, mr, _ in DISTRICTS:
    OFFICES.append({
        "office_code": f"OFF-{c}",
        "office_level": "DISTRICT",
        "division_code": d,
        "district_code": c,
        "name_en": f"District Information Office, {en}",
        "name_mr": f"जिल्हा माहिती कार्यालय {mr}",
        "sheet_label_mr": None,
        "in_source_sheet": True,
    })

# 6 Revenue Divisions mapping (for state administration reporting)
REVENUE_DIVISIONS = {
    "Konkan": ["MH-01", "MH-02", "MH-03", "MH-04", "MH-05", "MH-06", "MH-12"],
    "Pune": ["MH-07", "MH-08", "MH-09", "MH-10", "MH-11"],
    "Nashik": ["MH-21", "MH-22", "MH-23", "MH-24", "MH-25"],
    "Chhatrapati Sambhajinagar": ["MH-13", "MH-14", "MH-15", "MH-16", "MH-17", "MH-18", "MH-19", "MH-20"],
    "Amravati": ["MH-26", "MH-27", "MH-28", "MH-29", "MH-30"],
    "Nagpur": ["MH-31", "MH-32", "MH-33", "MH-34", "MH-35", "MH-36"],
}

VALID_DISTRICT_CODES = frozenset(d[0] for d in DISTRICTS)

# Lock reference baseline strictly to 36 administrative districts (MH-01 through MH-36)
assert len(DISTRICTS) == EXPECTED_DISTRICT_COUNT, (
    f"Maharashtra baseline must contain strictly {EXPECTED_DISTRICT_COUNT} districts, found {len(DISTRICTS)}"
)
assert len(VALID_DISTRICT_CODES) == EXPECTED_DISTRICT_COUNT, (
    "Duplicate district codes detected in DISTRICTS reference table"
)
assert VALID_DISTRICT_CODES == frozenset(f"MH-{i:02d}" for i in range(1, EXPECTED_DISTRICT_COUNT + 1)), (
    "District reference codes must span strictly MH-01 through MH-36"
)


def validate_district_id(district_id: Any) -> int:
    """Validate an integer district ID strictly within the 36 Maharashtra districts [1, 36]."""
    if district_id is None or isinstance(district_id, bool):
        raise DataValidationError("Missing or invalid district_id: expected integer in [1, 36].")
    try:
        did = int(district_id)
    except (TypeError, ValueError) as exc:
        raise DataValidationError(f"Invalid district_id '{district_id}': expected integer in [1, 36].") from exc

    if did < 1 or did > EXPECTED_DISTRICT_COUNT:
        raise DataValidationError(
            f"District ID {did} rejected: Maharashtra enforces strictly {EXPECTED_DISTRICT_COUNT} "
            f"administrative districts (1..36); a 37th or out-of-range district is prohibited."
        )
    return did


def validate_district_code(district_code: Any) -> str:
    """Validate and normalize a Maharashtra district code against the locked 36-district baseline."""
    if not isinstance(district_code, str) or not district_code.strip():
        raise DataValidationError("Missing or empty district_code; expected MH-01 through MH-36.")

    raw = district_code.strip().upper()
    match = re.fullmatch(r"MH-?(\d{1,2})", raw)
    if match:
        num = int(match.group(1))
        if num < 1 or num > EXPECTED_DISTRICT_COUNT:
            raise DataValidationError(
                f"District code '{district_code}' rejected: Maharashtra enforces strictly "
                f"{EXPECTED_DISTRICT_COUNT} administrative districts (MH-01 to MH-36)."
            )
        normalized = f"MH-{num:02d}"
    else:
        normalized = raw

    if normalized not in VALID_DISTRICT_CODES:
        raise DataValidationError(
            f"District code '{district_code}' is not in the authoritative 36-district Maharashtra registry."
        )
    return normalized


def validate_district_payload(payload: Dict[str, Any]) -> None:
    """Reject queries or payloads referencing a 37th district or invalid district identifiers."""
    if not isinstance(payload, dict):
        raise DataValidationError("Query/payload must be a dictionary.")

    for count_key in ("total_districts", "district_count", "num_districts"):
        if count_key in payload and payload[count_key] is not None:
            val = payload[count_key]
            if isinstance(val, bool) or not isinstance(val, int) or val != EXPECTED_DISTRICT_COUNT:
                raise DataValidationError(
                    f"Invalid {count_key}={val}: Maharashtra strictly enforces {EXPECTED_DISTRICT_COUNT} districts."
                )

    if "district_code" in payload and payload["district_code"] is not None:
        validate_district_code(payload["district_code"])

    if "district_id" in payload and payload["district_id"] is not None:
        validate_district_id(payload["district_id"])

    if "districts" in payload and isinstance(payload["districts"], (list, tuple)):
        if len(payload["districts"]) > EXPECTED_DISTRICT_COUNT:
            raise DataValidationError(
                f"District list length {len(payload['districts'])} exceeds strict {EXPECTED_DISTRICT_COUNT}-district limit."
            )
        for item in payload["districts"]:
            if isinstance(item, dict):
                if item.get("district_code") is not None:
                    validate_district_code(item["district_code"])
                if item.get("district_id") is not None:
                    validate_district_id(item["district_id"])
            elif isinstance(item, str):
                validate_district_code(item)
            elif isinstance(item, int):
                validate_district_id(item)


def validate_district_collection(
    records: Sequence[Dict[str, Any]],
    *,
    require_complete_state: bool = True,
) -> None:
    """Enforce strict 36-district baseline across district aggregations and rollups."""
    if not isinstance(records, (list, tuple)) or len(records) == 0:
        raise DataValidationError("District collection cannot be empty.")

    if len(records) > EXPECTED_DISTRICT_COUNT:
        raise DataValidationError(
            f"District collection contains {len(records)} entries; "
            f"strictly {EXPECTED_DISTRICT_COUNT} Maharashtra districts permitted."
        )

    seen_ids: Set[int] = set()
    seen_codes: Set[str] = set()

    for rec in records:
        if not isinstance(rec, dict):
            raise DataValidationError("Each district record must be a dictionary.")

        has_code = rec.get("district_code") is not None
        has_id = rec.get("district_id") is not None
        if not has_code and not has_id:
            raise DataValidationError("District record must specify 'district_code' or 'district_id'.")

        if has_code:
            code = validate_district_code(rec["district_code"])
            if code in seen_codes:
                raise DataValidationError(f"Duplicate district_code '{code}' in aggregation.")
            seen_codes.add(code)

        if has_id:
            did = validate_district_id(rec["district_id"])
            if did in seen_ids:
                raise DataValidationError(f"Duplicate district_id {did} in aggregation.")
            seen_ids.add(did)

    if require_complete_state and len(records) != EXPECTED_DISTRICT_COUNT:
        raise DataValidationError(
            f"Statewide district aggregation requires all {EXPECTED_DISTRICT_COUNT} districts, "
            f"received {len(records)}."
        )


SCORING_CONFIG_V1 = {
    "version": 3,
    "weights": {
        "response_velocity_sla": 0.35,
        "evidence_grounding_provenance": 0.35,
        "public_sentiment_risk": 0.30,
    },
    "parameters": {
        "normalization_range": [0.0, 1.0],
        "expected_districts": EXPECTED_DISTRICT_COUNT,
        "crisis_sla_minutes": 90,
    },
    "is_active": True,
    "notes": (
        "Authoritative three-pillar formula S = 0.35*P1 + 0.35*P2 + 0.30*P3 "
        "(Response Velocity & SLA Compliance 0.35, Evidence Grounding & Provenance 0.35, "
        "Public Sentiment & Risk Mitigation 0.30). Normalized [0.0, 1.0]; legacy TAT removed."
    ),
}
