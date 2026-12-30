"""Words that show which department a headline concerns.

Notation: a term is a small regular expression that must start at a word. A space also matches a hyphen. English terms end at a word
(plural and possessive allowed) unless they end in *. Devanagari terms accept any ending, because Marathi and Hindi inflect words,
unless they end in $.

FIRM terms decide by themselves. YIELDING terms do too, but not in a crime story. WEAK terms are general words such as school, hospital or
arrest: they need a second signal elsewhere in the headline. LAST terms count only when nothing else was found. NOTHING lists phrases that contain a term but mean something else.
"""

FIRM = {
    "DEPT-HOME": [
        "police*", "(?-i:cops?|Cops?)", "(?:\\d+|two|three|four|five|six|seven|eight|nine|ten|duo|trio|couple) (?:booked|held)", "crime", "criminal", "murder*", "rape[sd]?", "rapist", "molest*", "sexual(?:ly)? (?:assault|harass|abuse)*",
        "attacked (?:with|by)", "stabb*", "robb(?:ed|ery|eries|ers?)", "theft", "thie(?:f|ves)", "burglar*", "kidnap*", "abduct*",
        "extort*", "dup(?:ed|ing|es)", "swindl*", "siphon*", "cyber ?(?:attack|crime|police|fraud|cell|security)*",
        "digital arrest", "gangsters?", "gang ?war", "narcotic*", "drugs? (?:bust|case|racket|peddl|haul|seiz|traffick)*", "mephedrone", "ganja",
        "contraband", "firearms?", "pistols?", "shot dead", "shoot-?out", "(?:main|prime|key|co|murder|rape|firing|two|three|four|five|\\d+) accused", "acquit*", "convict(?:ed|ion|s)?", "charge ?sheet*",
        "remand", "(?-i:FIR|FIRs)", "booked for",
        "suicide", "missing (?:girl|boy|child|woman|man|teen)", "body found", "bod(?:y|ies) (?:of|recovered)", "(?-i:ACB|SIT|ATS|CID|MCOCA|POCSO|NDPS|PSI)",
        "bribe*", "prison*", "inmates?", "home (?:department|minister)", "home guards?", "traffic (?:police|jam|snarl|diversion|curb|restriction|advisory|violat|changes|cop)*",
        "hit and run", "crash(?:es)? (?:kills|on|leaves)", "killing", "killer", "brawl", "absconding", "hacked to death", "strangl*", "gunned down", "gunshot", "culprits?", "lynch*", "stalk(?:ed|er|ers|ing)", "ransom", "blackmail*", "bomb (?:threat|hoax)", "counterfeit", "dacoit*", "brothel", "human trafficking", "road rage", "road safety", "speeding", "driving permits?", "minor girl", "knif(?:e|es|ed|ing)", "stabs", "vandali[sz]*", "(?:police|drug|excise) raid*", "mowed down", "rams? into", "rammed into", "snatch(?:ed|ing|er|ers)", "run over", "drunk driv*", "(?:biker|motorist|pedestrian|driver|cyclist|scooterist|rider)s? (?:killed|dies|dead|injured)",
        "vehicles? (?:registration|hit)*", "(?-i:RTO|RTOs|MSRTC|HSRP)", "st bus(?:es)?", "driving licen[cs]e", "excise (?:department|staff|official|officer|raid)*", "illicit liquor", "spurious liquor",
        "auto ?rickshaw (?:driver|fare|union)", "helmet (?:rule|drive|compulsory)",
        "पोल[िी]स", "पुलिस", "गुन्ह", "गुन्हेगार", "क्राईम", "गिरफ्तार", "जेरबंद", "ताब्यात घे", "पोलिसांच्या ताब्यात", "खून$", "खुन[ाी]", "हत्या", "हत्ये", "बलात्कार", "विनयभंग",
        "छेडछाड", "गंड[ाव]", "चोर(?:ी|ट|ां|ा|ले|$)", "चोऱ्या", "(?:वाहन|दुचाकी|मोबाईल|मंगळसूत्र|सोनसाखळी|केबल|गॅस|डिझेल) ?चोर", "घरफोड", "दरोड", "लुट(?:ल|ारू|ी)", "लूट(?:$|मार|ल)", "अपहरण", "खंडणी", "हाणामारी", "फरार", "भामट", "लुबाड", "संशयित", "तडीपार", "मोक्का", "मकोका", "निर्घृण", "कुऱ्हाड", "कुंटणखान", "वेश्याव्यवसाय", "ब्लॅकमेल", "बनावट नोट", "लैंगिक", "शोषण", "धिंगाणा", "रस्ता सुरक्षा", "हेल्मेट", "मारहाण", "चाकू(?!र)", "कोयत", "गोळीबार",
        "पिस्तूल", "पिस्तुल", "काडतु", "काडतूस", "आरोपी", "जामीन", "दोषारोपपत्र", "तस्कर", "गांजा", "ड्रग्ज", "ड्रग्स", "एमडी ड्रग", "अमली", "अंमली", "जुगार", "मटका अड्ड", "अवैध दारू", "गावठी दारू", "हातभट्टी",
        "देशी दारू", "विदेशी दारू", "उत्पादन शुल्क", "आत्महत्य", "टोकाचं पाऊल", "टोकाचे पाऊल", "गळफास", "मृतदेह", "नराधम", "टोळी", "टोळक", "टोळ्या", "बेपत्ता", "कारागृह", "कैदी", "कैद्य", "लाचखोर",
        "लाच(?:$|लुचपत|ेच)", "लाचप्रकर", "गृह ?विभाग", "गृहमंत्री", "गृहमंत्र्य", "होमगार्ड", "बंदोबस्त", "नाकाबंदी", "दंगल ?(?:खोर|ीत|ग्रस्त|प्रकर)", "सायबर", "ट्रॅफिक", "वाहतूक (?:कोंडी|पोल|नियम|शाखा|मार्ग|बंद|वळव)", "वाहतुकीत बदल",
        "वाहतुकीची कोंडी", "आरटीओ", "परिवहन (?:विभाग|कार्याल|मंत्री|महामंडळ)", "एसटी ?(?:बस|महामंडळ|चाल|कर्मचारी|प्रवास|आगार)", "एसटीच", "लालपरी", "पाकीटमार", "सराईत", "एसीबी", "जाळपोळ",
        "हिट अँड रन", "सुपारी देऊन", "हनी ?ट्रॅप", "ऑनलाइन गंड", "दामिनी पथक", "दुचाकीस्वार", "दुचाकी घसर", "धडक(?:ून|ेने)", "लंपास", "छळा?प्रकरण", "वार केल", "वार करून",
    ],
    "DEPT-REV": [
        "revenue (?:department|minister|officer|official)", "tehsildars?", "tahsildars?", "talathis?", "sub ?divisional officer", "(?-i:SDO|SDM)", "land acquisition", "7/12", "satbara", "land records?",
        "stamp duty", "ready reckoner", "sand (?:mining|mafia|smuggl)*", "mining irregularit*", "illegal mining", "minor minerals?", "forest (?:department|dept|official|officer|land|guard|minister|fire|range)", "leopards?", "tiger (?:reserve|attack|death|census|cub)", "tigers?", "tigress(?:es)?",
        "wildlife", "human ?animal conflict", "flood(?:s|ed|ing)?", "flood ?(?:hit|affected|relief)", "disaster (?:management|response|relief)", "(?-i:NDRF|SDRF)", "cyclones?", "earthquakes?", "cloudburst", "landslides?", "tourists? (?:stranded|safe|evacuat)*", "evacuat(?:ed|ion)",
        "relief and rehabilitation", "land survey", "encroach\\w* on (?:government|forest) land", "gairan", "farm road",
        "महसूल", "महसुल", "तहसीलदार", "तहसिलदार", "तलाठी", "तलाठ्य", "प्रांताधिकारी", "मंडल अधिकारी", "भूसंपादन", "भूमी अभिलेख", "भूमि ?अभिलेख", "सातबार", "सात ?बारा उतार", "७/१२", "मुद्रांक", "रेडीरेकनर", "रेडी रेकनर", "फेरफार", "वाळू(?!ज)", "वाळु(?!ज)", "रेती", "गौण खनिज",
        "मुरूम", "वन ?विभाग", "वनविभाग", "वनक्षेत्र", "वनमंत्री", "वनरक्षक", "वनजमीन", "वनाधिकारी", "वनपरिक्षेत्र", "बिबट", "वाघां", "वाघाच", "वाघाने", "वाघिण", "वाघीण", "व्याघ्र", "वन्यजीव", "वन्यप्राण", "पूरग्रस्त", "पुरग्रस्त", "पूरस्थिती", "महापूर", "अतिवृष्टी", "अतिवृष्ट", "आपत्ती व्यवस्थापन",
        "नैसर्गिक आपत्ती", "एनडीआरएफ", "भूकंप", "चक्रीवादळ", "दरड (?:कोसळ|ग्रस्त)", "गायरान", "शेतरस्त", "पाणंद रस्त", "नुकसानीचे पंचनामे", "पंचनाम", "वीज (?:पडून|कोसळ|अंगावर)", "गारपीट",
    ],
    "DEPT-FIN": [
        "gst", "state budget", "maharashtra budget", "finance (?:department|minister ajit)", "state(?:'s)? (?:debt|finances|exchequer|tax)", "pay commission", "old pension scheme", "supplementary demands", "treasury (?:department|office)",
        "जीएसटी", "वस्तू व सेवा कर", "राज्याचा अर्थसंकल्प", "राज्याच्या अर्थसंकल्प", "वित्त विभाग", "अर्थ विभाग", "वेतन ?आयोग", "जुनी पेन्शन", "जुन्या पेन्शन", "महागाई भत्त", "कोषागार", "पुरवणी मागण्य", "राज्यावर(?:ील)? कर्ज", "राज्याची तिजोरी", "राज्याच्या तिजोरी",
    ],
    "DEPT-AGRI": [
        "agricultur*", "agri ?(?:department|minister|produce)", "crops", "crop (?:loss|damage|insurance|price|yield|pattern|loan)*", "onion (?:price|farmer|grower|export|auction|market)*", "onions?", "soy(?:a)?bean", "cotton (?:price|farmer|grower|procure)*", "sugar ?cane", "fertili[sz]ers?", "farm (?:loan|loans|produce|distress)", "horticulture", "(?-i:APMC|APMCs|MSP|KVK)", "alphonso",
        "grape (?:grower|farmer|export)*", "kharif", "rabi (?:season|crop|sowing)",
        "कृषी", "कृषि", "प[िी]क(?:$|ां|ाच|ास|ावर|पेर|पाणी|े$)", "कांदा$", "कांदे$", "कांद्या", "गहू$", "गव्हा", "गुळा", "भाजीपाल", "सोयाबीन", "कापूस", "कापसा", "ऊस$", "उसा(?:ला|च्या|चा|ची|चे|साठी)", "ऊस ?(?:दर|उत्पाद|गाळप)", "द्राक्ष", "डाळिंब", "बियाण", "खत(?:ांच|े$|ांचा|विक्र|टंचाई)", "रासायनिक खत", "बाजार ?समिती", "कृषी विद्यापीठ", "agricultural universit*", "खरीप", "रब्बी", "फळबाग", "केळी उत्पाद", "बटाट",
        "टोमॅटो", "तूर खरेदी", "हमीभाव", "कर्जमाफी", "पेरणी", "शेतमाल", "शेतीमाल", "किसान मेळाव", "शेतकरी आत्महत्य", "शेतकऱ्यां(?:च्या|ची)? आत्महत्य", "farmer(?:s|'s|s')? suicides?", "ज्वारी", "हापूस", "शेततळ", "nafed", "नाफेड", "एफआरपी", "(?-i:FRP)", "ठिबक सिंचन", "पीक ?कर्ज", "फवारणी", "हरभरा", "मका$", "कडधान्य", "संत्र[ाी]", "मोसंबी", "हळद (?:उत्पाद|दर)",
    ],
    "DEPT-UD": [
        "footpaths?", "street ?lights?", "e-? ?bus(?:es)?", "hoardings?", "पथदिव", "ड्रेनेज", "होर्डिंग", "पार्किंग", "पुनर्विकास", "skywalks?", "पदपथ", "encroach*", "garbage", "solid waste", "waste (?:collection|segregation|processing|dump)*", "dumping ground", "sew(?:age|er|ers|erage)", "storm ?water drain", "drainage", "drains", "property tax*", "water (?:cut|cuts|tanker|tankers|meter)", "town planning", "development plan",
        "(?-i:MMRDA|CIDCO|PMRDA|NMRDA|MMRCL|NMMT|PMPML|FSI|TDR)", "urban development", "hawkers?", "street vendors?", "stray dogs?", "parking (?:norm|policy|lot|space|fee|charge|plaza)*", "illegal (?:construction|building|structure|hoarding)*", "unauthori[sz]ed (?:construction|building|structure)*", "building (?:plan|permission)*", "nullah*", "desilting", "coastal road",
        "municipal (?:school )?budget", "bmc(?:'s)? budget",
        "अतिक्रमण", "कचर(?:[ाे]|्य)", "अग्निशमन", "fire (?:brigade|department|noc|safety|audit)", "घनकचर", "सांडपाणी", "मलनिस्सारण", "मलनिःसारण", "भुयारी गटार", "गटार", "नालेसफाई", "मालमत्ता ?कर", "घरपट्टी", "अनधिकृत (?:बांधकाम|इमारत|होर्डिंग|फलक)", "अवैध बांधकाम", "एमएमआरडीए", "सिडको", "पीएमआरडीए", "नगर ?विकास", "नगररचना", "विकास आराखड", "फेरीवाल", "भटक्या कुत्र", "मोकाट (?:कुत्र|जनावर)", "पीएमपी",
        "सफाई ?(?:कामगार|कर्मचारी)", "स्वच्छ सर्वेक्षण", "पाणीपट्टी", "अस्वच्छत", "भूखंड(?=.*(?:पालिका|सिडको))", "सिंहस्थ(?=.*काम)", "गाळेधारक", "शहर विकास", "शहराचा विकास", "पाणीकपात", "धोकादायक इमारत",
    ],
    "DEPT-PWD": [
        "public works", "(?-i:PWD|MSRDC|NHAI)", "pot ?holes?", "road (?:repair|repairs|widening|work|works|construction|project|projects|concretisation)", "ring road", "bridge (?:repair|collapse|work|audit|project|inaugurat)*", "samruddhi",
        "सार्वजनिक बांधकाम", "काँक्रीटीकरण", "काँक्रिटीकरण", "बांधकाम विभाग", "रस्ता (?:दुरुस्ती|रुंदीकरण|काँक्रीट|कॉंक्रिट|काम|खड)", "(?:रस्त्या|मार्गा)(?:चे|च्या|ची|ंची|ंचे|ंच्या) (?:काम|दुरुस्ती|दुरवस्था|दुर्दशा|रुंदीकरण|काँक्रीट|डांबरीकरण|दुर्दशे|भूमिपूजन)", "रस्ते (?:काम|दुरुस्ती|विकास)", "डांबरीकरण", "रस्त्यावर(?:ील)? खड्ड", "खड्ड(?:े|्यां)", "टोल(?:$|नाक|माफ|वसुली)", "रिंग ?रोड", "रिंगरोड", "समृद्धी महामार्ग", "पुला(?:चे|च्या) (?:काम|दुरुस्ती|बांधकाम|उद्घाटन|लोकार्पण)", "एमएसआरडीसी",
    ],
    "DEPT-PH": [
        "public health", "health (?:department|minister|centre|center|centres|centers|workers?|officials?|services|scheme|camp|camps|facilit|infrastructure)*", "civil hospital", "vaccin*", "immuni[sz]ation", "dengue", "malaria", "chikungunya", "swine flu", "h1n1", "(?-i:GBS|HMPV|HIV|TB)", "tuberculosis", "leprosy", "outbreak", "measles", "epidemic", "asha workers?",
        "organ donat*", "ambulances?", "blood (?:bank|banks|shortage)", "cancer (?:patient|hospital|screening|care)*", "food poisoning", "infant mortality", "maternal (?:death|mortality)*",
        "आरोग्य ?(?:विभाग|मंत्री|केंद्र|सेव|शिबिर|यंत्रण|तपासणी|अधिकारी|उपकेंद्र|संचालक|कर्मचारी|सुविध|पथक|भरती)", "जिल्हा रुग्णालय", "जिल्हा शल्य", "उपजिल्हा रुग्णालय", "ग्रामीण रुग्णालय", "लसीकरण", "लसीकरणा", "डेंगी", "डेंग्यू", "मलेरिया", "हिवताप", "चिकुनगुनिया", "स्वाईन फ्लू", "क्षयरोग", "कुष्ठरोग", "साथरोग", "साथीच्या रोग", "साथीचे आजार", "रुग्णवाहिक", "(?:रक्त|स्तन)?कर्करोग", "virus", "rabies", "व्हायरस", "सर्पदंश", "रक्तपेढ", "अवयवदान", "विषबाधा", "आशा (?:सेविक|स्वयंसेविक|वर्कर)", "जीबीएस", "कुपोषण", "कॅन्सर तपासणी", "नेत्र(?:तपासणी|शस्त्रक्रिया|दान)",
    ],
    "DEPT-MEDED": [
        "medical (?:college|colleges|education|admission|seats?|students?)", "mbbs", "neet ?pg", "(?-i:MARD|MUHS|FDA)", "resident doctors?", "nursing colleges?", "sassoon", "jj hospital", "food and drug*", "food adulterat*", "adulterated (?:food|milk|paneer|sweets|khoya)", "pharmacy colleges?", "spurious (?:drug|medicine)*", "dental college",
        "वैद्यकीय ?(?:महाविद्यालय|शिक्षण|प्रवेश)", "मेडिकल कॉलेज", "एमबीबीएस", "निवासी डॉक्टर", "मार्ड$", "एफडीए", "अन्न व औषध", "अन्न आणि औषध", "औषध प्रशासन", "ससून", "भेसळ", "बनावट औषध", "जे ?जे रुग्णालय", "घाटी रुग्णालय", "नर्सिंग कॉलेज",
    ],
    "DEPT-SES": [
        "school education", "schoolteachers?", "schoolchildren", "(?-i:RTE|TET|SSC|HSC|NCERT|SCERT|TAIT)", "(?:class|std) (?:10|12|x|xii)(?: board| exam)*", "board exams?", "fyjc", "junior colleges?", "zp schools?", "civic schools?", "municipal schools?", "education (?:officer|inspector)s?",
        "शालेय ?शिक्षण", "शिक्षणाधिकारी", "शिक्षण (?:विभाग|उपसंचालक|मंडळ|आयुक्त|मंत्री)", "शाळाबाह्य", "(?:जिल्हा परिषद|झेडपी|जि\\.? ?प\\.?|महापालिका|पालिका|मनपा)(?:ेच्या|ेची|च्या)? (?:शाळ|प्राथमिक शाळ)", "दहावी", "बारावी", "आरटीई", "टीईटी", "अकरावी प्रवेश", "पटसंख्य", "शिक्षक ?भरती", "शिक्षणसेवक",
    ],
    "DEPT-HTE": [
        "higher education", "(?-i:SPPU|UGC|AICTE|NEP|NIRF)", "technical education", "vice ?chancellors?", "polytechnics?", "mht ?cet", "cet (?:cell|exam)", "phd", "engineering (?:admission|seat|student|cap)*", "semester",
        "उच्च (?:व तंत्र ?|आणि तंत्र ?|तंत्र ?)?शिक्षण", "तंत्र ?शिक्षण", "तंत्रनिकेतन", "कुलगुरू", "कुलगुरु", "कुलसचिव", "सीईटी", "पदवी (?:प्रदान|प्रवेश|अभ्यासक्रम|परीक्षा)", "दीक्षान्त", "दीक्षांत", "शैक्षणिक शुल्क", "परीक्षा शुल्क", "पीएचडी", "अधिसभा", "सिनेट निवड",
    ],
    "DEPT-IND": [
        "midc", "industr(?:y|ies) (?:department|minister)", "industrial (?:estate|area|policy|corridor|township|park|zone|safety|investment)", "industrial (?:unit|project)s?", "msmes?", "investment (?:proposal|summit|project|pledge|mou)*", "mous?", "investments? (?:of|worth)", "invest(?:s|ed)? (?:rs|₹)", "semiconductor", "maitri portal", "data cent(?:re|er) (?:park|project|policy)",
        "एमआयडीसी", "औद्योगिक", "सामंजस्य करार", "(?:कोटी|कोटींची|कोटींच्या|कोटीची) (?:रुपयांची |रुपयांच्या )?गुंतवणूक", "नव्या गुंतवणुकी",
    ],
    "DEPT-ENERGY": [
        "electricity", "power (?:cut|cuts|outage|outages|supply|tariff|tariffs|failure|plant|consumer|consumers|bill|bills|theft|generation|demand|company|companies)", "blackout", "load ?shedding", "msedcl", "mahavitaran", "mahagenco", "mahatransco", "(?-i:MERC)", "mseb", "discoms?", "smart (?:pre-?paid )?meters?", "solar (?:power|energy|project|plant|park|pump|pumps|rooftop)", "rooftop solar", "energy (?:department|minister)", "thermal power",
        "वीज(?:$|बिल|पुरव|ग्राहक|चोर|दर|वाहिन|निर्मिती|तोडणी|जोडणी|पंप|मीटर|खांब|कर्मचारी|यंत्रण|तार|कपात|वितरण)", "विजेच", "विजेअभावी", "विजे(?:चा|च्या)", "महावितरण", "महापारेषण", "महानिर्मिती", "भारनियमन", "लोडशेडिंग", "सौर ?(?:ऊर्जा|उर्जा|प्रकल्प|पॅनल|पॅनेल|वीज)", "रोहित्र", "ट्रान्सफॉर्मर", "ऊर्जा(?:मंत्री| विभाग)", "स्मार्ट मीटर", "औष्णिक", "बिजली",
    ],
    "DEPT-WR": [
        "जलाशय", "(?:ujani|koyna|jayakwadi|khadakwasla) (?:water|dam|level|backwater)*", "(?:उजनी|कोयना|कोयने|जायकवाडी|खडकवासल)[ा-ौ]?(?:चे|च्या|तून|त)? पाणी", "dams?", "irrigation", "water resources?", "reservoirs?", "canals?", "barrages?", "river ?link*", "lake levels?", "water stock", "water storage", "krishna valley",
        "धरण(?:$|ात|ाच|ाम|ाव|ास|ांत|ांच|ांम|क्षेत्र|साठ|ग्रस्त|ालगत)", "धरणे (?:भर|तुडुंब|फुल)", "सिंचन", "जलसंपदा", "पाणीसाठ", "जलसाठ", "कालव(?!श)", "बंधार", "वळण योजन", "नदी ?जोड", "आवर्तन", "पाटबंधारे", "पाण्याचा विसर्ग", "पाणी सोड", "विसर्ग", "उपसा ?(?:सिंचन|योजन)", "लाभक्षेत्र", "पाणी ?वाटप",
    ],
    "DEPT-WCD": [
        "women and child*", "anganwadis?", "aanganwadis?", "women'?s commission", "child (?:marriage|marriages|welfare|adoption)", "icds", "malnutrition", "malnourish*", "observation home", "shelter home",
        "महिला (?:व|आणि|एवं) बाल ?(?:विकास|कल्याण|विकास)", "महिला ?बालविकास", "अंगणवाडी", "अंगणवाड्य", "आंगनबाड़ी", "पोषण आहार", "मदतनिस", "मदतनीस", "महिला आयोग", "बालविवाह", "बाल विवाह", "बालगृह", "निरीक्षणगृह", "बालसंगोपन",
    ],
    "DEPT-SJSA": [
        "social justice", "social welfare (?:department|officer|minister|hostel)*", "scheduled castes?", "transgenders?", "disabled persons?", "persons? with disabilit*", "divyang*", "(?-i:BARTI)",
        "सामाजिक न्याय", "समाज ?कल्याण", "अनुसूचित जाती", "अनुसूचित जाति", "दिव्यांग", "तृतीयपंथी", "भटक्या जमाती", "भटक्या (?:व |आणि )?विमुक्त", "विमुक्त जाती", "बार्टी$", "मागासवर्गीय (?:विद्यार्थी|वसतिगृह|वस्ती)",
    ],
    "DEPT-LAB": [
        "labou?r (?:department|minister|commissioner|law|laws|codes?|court|union|unions)", "minimum wages?", "child labou?r", "bonded labou?r*", "trade unions?", "gig workers?", "construction workers?", "workers'? (?:strike|union|protest|rights)", "wage (?:hike|dispute)",
        "बांधकाम कामगार", "कामगार (?:विभाग|मंत्री|आयुक्त|कायद|न्यायालय|संघटन|कल्याण|संहित|नोंदणी)", "बालकामगार", "बाल कामगार", "किमान वेतन", "वेठबिगार", "असंघटित कामगार", "कामगारांच(?:े|्या|ा|ी)", "कामगारांना", "यंत्रमाग कामगार", "माथाडी",
    ],
    "DEPT-ENV": [
        "environment (?:department|minister|clearance)", "polluti*", "pollut(?:ed|ing|ants?)", "air quality", "aqi", "mpcb", "mangroves?", "(?-i:CRZ|NGT)", "wetlands?", "biomedical waste", "single ?use plastic", "plastic ban", "carbon emission*", "flamingo(?:s|es)?", "eco ?sensitive",
        "(?:ध्वनि|ध्वनी|वायु|वायू|जल)?प्र(?:दू|दु)षण", "smog", "dust", "धूळ", "धुळी(?:चे|च्या|ने|मुळे)", "हवेची गुणवत्ता", "हवा गुणवत्ता", "कांदळवन", "खारफुटी", "प्लास्टिक ?(?:बंदी|मुक्त)", "जैववैद्यकीय", "पाणथळ", "वसुंधरा दिन",
    ],
    "DEPT-LJ": ["law and judiciary", "lok adalats?", "legal aid", "fast ?track courts?", "charity commissioner", "advocates' protection act", "विधी व न्याय", "लोक ?अदालत", "लोकन्यायालय", "धर्मादाय", "विधी सेवा", "विधि सेवा", "न्यायालयीन", "खंडपीठ", "सर्किट बेंच"],
    "DEPT-IT": ["mahait", "e-?governance", "information technology (?:department|minister|policy)", "it (?:department|minister|policy) (?:of )?maharashtra", "aaple sarkar", "ai policy", "whatsapp governance", "maha ?net", "माहिती तंत्रज्ञान", "आपले सरकार", "ई ?-? ?गव्हर्नन्स", "महाआयटी", "ई ?-? ?ऑफिस", "सेतू केंद्र"],
    "DEPT-AHDF": [
        "dair(?:y|ies)", "milk (?:price|prices|procurement|producer|producers|supply|union|farmer|farmers|rate|rates)", "fisher(?:men|man|y|ies|folk)", "fishing (?:boat|boats|ban|community|harbour|season)", "animal husbandry", "livestock", "cattle", "veterinar*", "poultry", "bird flu", "avian (?:flu|influenza)", "lumpy", "amul", "gokul milk",
        "दूध (?:उत्पाद|संघ|दर|खरेदी|व्यवस|संकलन)", "दूध ?उत्पादक", "दुधा(?:चे|च्या|ला) (?:दर|भाव)", "दुग्ध", "डेयरी", "डेअरी", "मच्छ?[िी]मार", "मत्स्य", "मासेमार", "पशुसंवर्धन", "पशुपाल", "पशुधन", "पशुवैद्य", "जनावरां(?:चे|च्या|ना|ची|चा)", "लम्पी", "बर्ड फ्लू", "कुक्कुट", "शेळी ?पालन", "गोशाळ", "गोवंश",
    ],
    "DEPT-RDPR": ["rural development", "gram (?:panchayat|panchayats|sabha|sabhas)", "sarpanch(?:es)?", "panchayat raj", "(?-i:PESA)", "ग्रामविकास", "ग्राम ?पंचायत", "ग्रामपंचायत", "ग्रा\\.? ?पं", "पंचायत ?(?:राज|समिती)", "ग्राम ?सभ", "ग्रामसेवक", "ग्रामसेविक", "पेसा", "घरकुल", "ग्राम ?स्वच्छता", "ग्रामीण विकास", "बीडीओ", "गटविकास अधिकारी", "समृद्ध पंचायत", "मुख्यमंत्री समृद्ध"],
}

YIELDING = {
    "DEPT-PWD": ["toll (?:plaza|collection|waiver|booth|exemption)"],
    "DEPT-REV": ["droughts?", "unseasonal rains?", "heavy rains? (?:damage|hit|batter)*", "दुष्काळ(?!ी भाग)", "अवकाळी", "जमीन (?:मोजणी|वाटप|हस्तांतर)"],
    "DEPT-UD": ["metro", "मेट्रो", "मोनोरेल", "monorail", "नगरपालिक", "नगर ?परिषद", "नगर ?पंचायत", "municipal council"],
    "DEPT-LJ": ["(?-i:HC)", "high court", "(?:district|sessions|family|consumer|civil|bombay) (?:court|commission)s?", "bar council", "उच्च न्यायालय", "हायकोर्ट", "हाय कोर्ट", "जिल्हा न्यायालय"],
    "DEPT-RDPR": ["zilla parishad", "zp", "जिल्हा ?परिषद", "जि\\.? ?प\\.? (?:सद|अध्य|मुख्य|सीईओ)", "झेडपी"],
}

WEAK = {
    "DEPT-HOME": [
        "arrest*", "accidents?", "crash(?:es)?", "collid(?:es|ed)", "collision", "fraud*", "scam(?:s|ster|sters)?", "cheat(?:ed|ing)", "assault*", "jail*", "riots?", "firing", "custody", "bail", "nabbed", "detained", "smuggl*", "loot(?:ed|ing)?", "raid(?:s|ed)?",
        "accused", "seized", "clash(?:es)?", "drugs", "traffic", "liquor", "rickshaws?", "taxis?", "रिक्षा", "टॅक्सी",
        "अटक(?!ळ|ेपार)", "अत्याचार", "फसव(?:णू|णु|ल|िण)", "जप्त", "जेल", "तुरुंग", "वाहनचालक", "मांजा", "दुर्घटना", "अपघात", "धडकेत", "छाप[ाे]", "चोप$", "धमकावल", "मद्य", "वाहतूक", "वाहतुक",
    ],
    "DEPT-REV": ["forests?", "जंगल", "rehabilitation", "पुनर्वसन", "जमीन", "जमिनी", "district collectors?", "जिल्हाधिकारी", "जिल्हाधिकाऱ्यां", "वणव"],
    "DEPT-PWD": ["roads?", "bypass", "रस्त(?:ा|े|्या)", "बायपास", "बाह्यवळण", "highways?", "expressway", "fly ?overs?", "bridges?", "roads? (?:project|concret|damage|inaugurat)*", "महामार्ग", "उड्डाणपूल", "उड्डाणपुल", "पूल(?:$|ाच)", "पुला(?:च|ं)"],
    "DEPT-PH": ["hospitals?", "doctors?", "patients?", "health", "surger(?:y|ies)", "transplant*", "शस्त्रक्रिय", "medicines?", "disease", "healthcare", "covid*", "रुग्णालय", "दवाखान", "डॉक्टर", "रुग्णां", "रुग्णसेव", "आजाराच", "अस्पताल", "हॉस्पिटल", "आरोग्य", "कोरोना", "रक्तदान"],
    "DEPT-SES": ["schools?", "teachers?", "sports (?:complex|department|academy|minister)", "क्रीडा", "शाळ(?:$|ा|े|ां)", "शाळकरी", "शिक्षक(?:$|ां|ाच|ाने|ास)", "शिक्षिक", "स्कूल", "विद्यालय", "विद्यामंदिर", "विद्या मंदिर", "हायस्कूल"],
    "DEPT-HTE": ["colleges?", "(?:engineering|degree|law|arts|polytechnic|autonomous) colleges?", "scholarships?", "universit(?:y|ies)", "professors?", "faculty", "(?-i:MU|IIT|IITs|IIT-B|IIM|COEP|ICT|SNDT|VJTI|BCom|BA|BSc|TISS)", "विद्यापीठ", "महाविद्यालय", "प्राध्यापक", "अभियांत्रिकी", "आयआयटी", "कॉलेज"],
    "DEPT-IND": ["start-?ups?", "स्टार्टअप", "factor(?:y|ies)", "industr(?:y|ies)", "उद्योग(?!प|ा?नगर)", "उद्योजक"],
    "DEPT-SJSA": ["de-?addiction", "व्यसनमुक्ती", "नशामुक्ती", "वृद्धाश्रम"],
    "DEPT-WCD": ["women'?s empowerment", "महिला (?:सक्षमीकरण|सबलीकरण)"],
    "DEPT-ENV": ["environmental*", "climate (?:change|action)", "पर्यावरण", "हवामान ?बदल"],
    "DEPT-LJ": ["court", "judges?", "judiciary", "lawyers?", "न्यायालय", "कोर्ट", "न्यायमूर्ती", "न्यायाधीश", "वकील", "वकिलां"],
    "DEPT-LAB": ["कामगार"],
    "DEPT-RDPR": ["सरपंच"],
}

# Deaths and injuries are Home news when nothing else explains them
CASUALTIES = ["drown(?:s|ed)?", "killed", "kills", "dies", "dead", "injured", "मृत्यू", "जखमी", "बुडून", "हल्ल(?:[ाे]|्य)", "ठार"]
SEIZURE = ["seized", "raid(?:s|ed)?", "जप्त", "छाप[ाे]", "मांजा"]

LAST = {
    "DEPT-UD": ["(?-i:BMC|PMC|PCMC|NMC|NMMC|TMC|KDMC|MBMC|VVCMC|SMC)", "municipal (?:corporation|commissioner|body|chief)*", "civic (?:body|chief|administration|commissioner|department|official|amenit|works?)*", "(?-i:BEST)", "महा ?नगर ?पालिक", "महापालिक", "मनपा", "पालिक(?:े|ा)"],
    "DEPT-AGRI": ["farmers?", "शेतकर[ीय्ऱ]", "शेती", "किसान"],
}

# What makes a general word about government work: a body, a decision, money, or a service that fails
GOVERNMENT = [
    "government", "govt", "state (?:to|will|plans|orders|issues|clears|approves)", "ministers?", "cabinet", "fadnavis", "(?-i:CM|GR)", "department", "commissioner", "collector", "civic", "municipal", "(?-i:BMC|PMC|PCMC|NMC|TMC|ZP|MMRDA|CIDCO|PWD)", "polic(?:y|ies)", "rules?", "regulations?", "mandatory", "norms", "guidelines?",
    "sanction*", "approv*", "clear(?:s|ed)", "nod", "suspend*", "notices?", "probe", "inspect*", "audit*", "fund(?:s|ing)?", "budget", "grants?", "tender*", "crore", "cr", "vacan*", "recruit*", "appoint*", "shortage", "short of", "lack*", "delay*", "stalled", "pending", "repair*", "shut", "closed", "overcrowd*", "pleas?", "petitions?", "appeal", "याचिक", "सुनावणी", "negligence", "fees?", "admissions?", "exam*", "syllabus", "upgrade*", "assessment",
    "सरकार", "शासन", "शासकीय", "मंत्री", "मंत्र्यां", "मंत्रिमंडळ", "आयुक्त", "जिल्हाधिकारी", "प्रशासन", "महापालिक", "पालिक", "मनपा", "नगर ?परिषद", "जिल्हा ?परिषद", "निधी", "अनुदान", "मंजूर", "मंजुरी", "मान्यता", "परवान", "निविदा", "धोरण", "आदेश", "निर्णय", "नियम", "प्रस्ताव", "नोटीस", "चौकशी", "निलंब", "तपासणी",
    "टंचाई", "कमतरता", "अभाव", "तुटवड", "रखडल", "रिक्त", "भरती", "प्रलंबित", "दुरवस्था", "दुर्दश", "दुरुस्ती", "गैरसोय", "अडवणूक", "अडवणुक", "तक्रार", "जीर्ण", "धोकादायक", "बंद(?:$|च)", "शुल्क", "वेतन", "प्रवेश ?प्रक्रिय", "कोटी", "जागेबाबत", "जागेच", "काम(?:$|ा|े)", "अडसर",
]
# What makes a general word about crime or a road accident: police work, a victim described but not named, or a vehicle
CASE = [
    "cases?", "(?-i:FIR|FIRs)", "probe", "racket", "gang", "duo", "trio", "youth", "teen(?:ager)?s?", "biker", "motorist", "pedestrian", "truck", "bus", "scooter", "container", "tempo", "(?:man|woman|boy|girl|student|labourer|driver|engineer|teacher)s?", "\\d+ (?:year|yr) old", "lakh", "crore", "cr", "illegal", "fake", "wife", "husband", "minor", "firearms?", "weapon*", "cyber",
    "snarl*", "jams?", "diver(?:t|ted|sion|sions)", "collid*", "ठप्प", "विस्कळीत", "बदल$", "नववर्ष", "curbs?", "fares?", "भाडे", "strike", "\\d+ (?:dead|killed|injured|hurt|held|arrested)", "more arrested", "arrested (?:for|in|with)",
    "गुन्ह", "पोल[िी]स", "प्रकरण", "तरुण", "युवक", "युवती", "महिले", "महिला", "मुली", "मुलाच", "चिमु", "विद्यार्थी", "जण", "दोघ", "तिघ", "चौघ", "वृद्ध", "दुचाकी", "ट्रक", "टेम्पो", "बस(?:$|च|ल)", "कंटेनर", "दुकान", "लाख(?:$|ांच)", "कोटी", "मुद्देमाल", "गळा", "नायलॉन", "विक्री",
]
CENTRAL_AGENCY = ["(?-i:ED|CBI|NIA|NCB|DRI|CISF|CRPF|BSF|RPF|SEBI|CBDT)", "enforcement directorate", "customs", "income ?tax", "(?:central|western|konkan|pune|indian) railways?", "ईडी", "सीबीआय", "एनआयए", "आयकर", "सीमाशुल्क", "रेल्वे (?:प्रशासन|बोर्ड|मंत्री|विभाग)", "भारतीय रेल"]
STATE_POLICE = ["police*", "(?-i:cops?|Cops?)", "पोल[िी]स"]

# A school, college or club doing its own thing is not news about the department
OWN_EVENT = [
    "alumni", "annual day", "gathering", "fest(?:ival)?", "golden jubilee", "silver jubilee", "tournaments?", "champion*", "wins", "bags", "felicitat*", "inter ?school", "inter ?collegiate", "seminar", "workshop", "exhibition", "celebrat*", "competitions?",
    "स्नेहसंमेलन", "स्नेहमिलन", "गॅदरिंग", "वार्षिक", "स्पर्ध", "महोत्सव", "दबदब", "घवघवीत", "सुयश", "यश$", "विजेत", "अजिंक्य", "सत्कार", "सन्मान", "गौरव", "माजी विद्यार्थी", "पुरस्कार", "प्रदर्शन", "सादरीकरण", "व्याख्यान", "कार्यशाळ", "चर्चासत्र", "जयंती", "पुण्यतिथी", "साजर", "मेळाव", "सहल", "उत्साहात", "संकल्प",
]
# One private party against another
PRIVATE_DISPUTE = ["defam*", "trademark", "copyright", "royalt(?:y|ies)", "ownership row", "insolvency", "(?-i:NCLT|NCLAT)", "personality rights", "divorce", "google", "(?-i:Meta)", "whatsapp", "amazon", "netflix", "बदनामी", "मानहानी", "अब्रूनुकसान", "घटस्फोट"]

# City water is the city's work. Village water belongs to a department that is not among the 21.
WATER = [
    "water (?:supply|shortage|crisis|scarcity|woes|pipeline|connection|connections)", "drinking water",
    "पाणी ?टंचाई", "पाणीटंचाई", "पाणी ?पुरवठ", "पाणीपुरवठ", "पाणी ?प्रश्न", "पिण्याच(?:े|्या) पाण", "नळ ?(?:जोडणी|कनेक्शन|योजन|पाणी)", "पाण्यासाठी", "जलवाहिनी", "पाणी योजन",
]
CITY = [
    "mumbai", "navi mum", "thane", "pune", "pimpri", "pcmc", "nagpur", "nashik", "aurangabad", "sambhajinagar", "solapur city", "kolhapur city", "kalyan", "dombivli", "vasai", "virar", "panvel", "bhiwandi", "ulhasnagar", "mira ?bhayandar", "bmc", "pmc", "nmmc", "municipal", "civic", "city",
    "मुंबई", "ठाण", "पुण", "पिंपरी", "चिंचवड", "नागपूर शहर", "नाशिक शहर", "छत्रपती संभाजीनगर", "कल्याण डोंबिवली", "कल्याण(?:मध्ये|मधील|शहर|पूर्व|पश्चिम)", "कल्याण (?:शहर|पूर्व|पश्चिम|तालुक)", "डोंबिवली", "वसई", "विरार", "पनवेल", "भिवंडी", "उल्हासनगर", "महापालिक", "महानगरपालिक", "मनपा", "पालिक", "नगरपरिषद", "नगरपालिक", "शहर",
]

NOTHING = [
    "(?:at|near|outside|opposite|behind) (?:(?:the|a) )?(?:[a-z']+ ){0,2}(?:school|college|hospital|bridge|flyover|university|court|metro station|dam)",
    "(?:school|college|hospital|dam|court|metro|jail|canal|police station) (?:premises|area|road)", "(?:जेल|कॉलेज|कालवा|कॅनॉल|कोर्ट) रोड", "रुग्णालयात (?:दाखल|उपचार)", "रुग्णालयाजवळ", "शाळेजवळ", "महाविद्यालयाजवळ", "धरणाजवळ",
    "accident insurance", "riots? of (?:colou?rs?|flavou?rs?)", "firing (?:employees|staff|workers)", "अटके?पार",
    "home (?:loan|loans|buyer|buyers|ground|remedies|decor|run|minister (?:amit )?shah)", "heart attack", "panic attack", "tax evasion", "कर ?चोरी", "चोरट्या नजर", "metro cit(?:y|ies)", "health (?:insurance|tips|benefits)", "financial health",
    "driving schools?", "old school", "investment fraud", "body ?guard", "chitra wagh", "crash ?course", "stock market crash", "market crash", "tiger (?:shroff|global|memon)", "ek tha tiger", "flood of", "floodlights?", "bridge the gap", "crop top", "gold dig*",
    "चित्रा वाघ", "धरणे (?:आंदोलन|धर)", "वाहतूक बेट", "पि(?:क|कअ)प", "पिक ?अप", "शेतकरी कामगार पक्ष", "एसटी (?:आरक्षण|प्रवर्ग)", "मन की बात", "ऊर्जा सुरक्षा", "लोकसभा", "मटका किंग", "चोरी चोरी", "जेलीफिश", "जेलर", "मंत्रालयात", "हृदयविकार", "कोर्टात चेंडू", "टेनिस कोर्ट", "tennis court", "food court", "court of public opinion",
    "(?:मत|व्होट|वोट) ?चोर", "vote (?:theft|chori)", "डिपॉझिट जप्त", "अनामत (?:रक्कम )?जप्त", "child custody", "air (?:pistol|rifle)", "\\d+ ?m (?:pistol|rifle)", "school of thought",
    "fire(?:s|d)? (?:broadside|salvo)", "firing salvo", "war crimes?", "हत्या ?कां?ड चित्रपट", "attacked (?:the )?(?:bjp|congress|shinde|fadnavis|thackeray|government|opposition|ruling|mahayuti|mva)", "clash of", "एल्गार", "जप्तीची नोटीस",
]

ELECTION = [
    "elections?", "polls?", "poll ?bound", "candidat*", "seat ?sharing", "voters?", "voting", "ballot", "campaign(?:s|ing)? for", "nomination(?:s)?", "mayor (?:post|race)", "निवडणूक", "निवडणुक", "उमेदवार", "मतदान", "मतदार(?!संघ)", "मतमोजणी", "जागावाटप", "प्रचार ?सभ", "नगराध्यक्ष", "महापौर ?पद", "चुनाव",
]

SHOWBUSINESS = [
    "films?", "movies?", "bollywood", "box office", "actors?", "actress(?:es)?", "trailer", "web ?series", "netflix", "ott", "teaser", "biopic", "bigg boss", "serial(?:s)? (?:actor|actress|trp)", "celebrit(?:y|ies)", "sequel", "starrer", "चित्रपट", "सिनेम", "मालिक(?:ेत|ेच|ा$)", "अभिनेत", "अभिनेत्री", "बॉलिवूड", "बॉलीवूड", "वेब ?सीरिज", "वेबसीरिज", "ट्रेलर", "बॉक्स ऑफिस", "फिल्म",
    "cricket*", "ipl", "t20*", "odis?", "test match", "world cup", "wickets?", "bowler", "ranji", "premier league", "football", "wpl", "kohli", "rohit sharma", "क्रिकेट", "आयपीएल", "टी ?२०", "टी ?20", "विश्वचषक", "रणजी", "विकेट", "गोलंदाज", "फलंदाज", "कसोटी सामन",
    "sensex", "nifty", "stock (?:market|price|prices)", "share (?:market|price|prices)", "shares (?:fall|rise|jump|surge|slump)", "ipo", "mutual funds?", "gold (?:price|prices|rate|rates)", "bitcoin price", "शेअर (?:बाजार|मार्केट)", "शेअर्स", "सेन्सेक्स", "निफ्टी", "सोन्याचे (?:दर|भाव)", "सोन्याच्या दर", "म्युच्युअल फंड",
    "horoscope", "recipes?", "राशी ?भविष्य", "राशिभविष्य", "आजचे भविष्य", "रेसिपी", "home remed*", "skin ?care", "weight loss", "health (?:tips|benefits)", "आरोग्यासाठी (?:फायदेशीर|उपयुक्त|लाभदायक)", "घरगुती उपाय", "वजन कमी",
]
REAL_CRIME = ["arrest*", "(?-i:FIR|FIRs)", "booked", "murder*", "extort*", "robb(?:ed|ery)", "stabb*", "shot dead", "अटक(?!ळ)", "गुन्हा दाखल", "अपघात", "accidents?", "हत्या", "फसवणूक", "फसवणु"]

CENTRAL = [
    "union (?:minister|ministry|cabinet|government|home|budget)", "central government", "lok sabha", "rajya sabha", "parliament", "pm modi", "prime minister", "narendra modi", "president (?:droupadi )?murmu", "vice president", "amit shah", "rajnath", "supreme court", "indian (?:army|navy|air force)", "isro", "drdo", "niti aayog", "rbi",
    "केंद्रीय", "केन्द्रीय", "मंत्रालय (?:ने|की|के|का|और|द्वारा|में)$", "मंत्रालयाने", "राष्‍?ट्रपति", "राष्ट्रपती", "उपराष्ट्रपति", "रक्षा मंत्री", "लोक ?सभा अध्यक्ष", "संसद", "प्रधानमंत्री", "अमित शाह", "अमित शहा", "नई दिल्ली", "सर्वोच्च न्यायालय", "सुप्रीम कोर्ट", "भारत (?:की|के|ने|में)$", "भारतीय मानक", "राज्यसभ",
]

OUTSIDE = [
    "kashmir", "jammu", "ladakh", "delhi", "noida", "gurugram", "gurgaon", "punjab", "haryana", "uttar pradesh", "(?-i:UP)", "lucknow", "varanasi", "ayodhya", "uttarakhand", "dehradun", "himachal", "shimla", "rajasthan", "jaipur", "gujarat", "ahmedabad", "surat", "vadodara", "madhya pradesh", "bhopal", "indore", "bihar", "patna", "jharkhand", "ranchi", "west bengal", "kolkata", "odisha", "bhubaneswar", "chhattisgarh", "raipur", "telangana", "hyderabad", "andhra", "karnataka", "bengaluru", "bangalore", "kerala", "kochi", "tamil nadu", "chennai", "goa", "assam", "guwahati", "manipur", "meghalaya", "tripura", "nagaland", "mizoram", "sikkim", "arunachal",
    "(?-i:US|USA|UK|UAE)", "america*", "trump", "pakistan*", "bangladesh*", "china(?! manja)", "chinese", "russia*", "ukrain*", "israel*", "gaza", "iran*", "iraq", "syria", "london", "britain", "british", "australia*", "sydney", "canada", "japan", "nepal", "sri lanka", "afghan*", "france", "germany", "dubai", "indonesia", "thailand", "venezuela", "korea", "africa", "brazil", "mexico",
    "जम्मू", "काश्मीर", "कश्मीर", "लडाख", "दिल्ली", "पंजाब", "हरियाण", "उत्तर ?प्रदेश", "लखनऊ", "अयोध्य", "उत्तराखंड", "देहरादून", "हिमाचल", "राजस्थान", "जयपूर", "गुजरात", "अहमदाबाद", "मध्य ?प्रदेश", "भोपाल", "इंदूर", "बिहार", "झारखंड", "बंगाल", "कोलकात", "ओडिशा", "छत्तीसगड", "छत्तीसगढ़", "तेलंगण", "हैदराबाद", "आंध्र", "कर्नाटक", "बेंगळुरू", "बेंगलुरु", "बंगळुर", "केरळ", "केरल", "तामिळनाडू", "तमिलनाडु", "चेन्नई", "गोवा$", "गोव्यात", "आसाम", "असम", "बोडोलैंड", "पूर्वोत्तर", "मणिपूर", "मेघालय", "त्रिपुर[ाे]$", "नागालँड",
    "अमेरिक", "ट्रम्प", "ट्रंप", "पाकिस्तान", "बांगलादेश", "बांग्लादेश", "चीन(?:$|च|ने|मध्य)", "रशिया", "रूस$", "युक्रेन", "इस्रायल", "इराण", "लंडन", "ब्रिटन", "ऑस्ट्रेलिय", "कॅनडा", "जपान", "नेपाळ", "श्रीलंक", "अफगाण", "दुबई", "व्हेनेझुएल",
]
INSIDE = ["maharashtra", "fadnavis", "eknath shinde", "marath*", "महाराष्ट्र", "राज्यातील", "राज्यात$", "राज्य सरकार", "फडणवीस"]
