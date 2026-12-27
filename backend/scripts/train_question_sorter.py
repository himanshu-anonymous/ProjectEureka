"""Train the small question sorter that picks a Nirdeshak tool when no keyword rule matches.

It is a linear layer on the embeddings the server already runs, so it adds no new model to memory.
The practice questions are built here from patterns; evaluation questions must come from another file.

    python scripts/train_question_sorter.py --embeddings /models/embeddings --test evals/question_sorter_test.json --out DIR
"""

import argparse
import json
import random
from pathlib import Path
from typing import Dict, List, Tuple

import numpy as np

from eureka.copilot.question_normalizer import normalize_question

DISTRICTS = [
    ("Pune", "पुणे"), ("Nashik", "नाशिक"), ("Palghar", "पालघर"), ("Thane", "ठाणे"), ("Nagpur", "नागपूर"), ("Beed", "बीड"),
    ("Satara", "सातारा"), ("Sangli", "सांगली"), ("Solapur", "सोलापूर"), ("Kolhapur", "कोल्हापूर"), ("Latur", "लातूर"),
    ("Jalgaon", "जळगाव"), ("Dhule", "धुळे"), ("Nandurbar", "नंदुरबार"), ("Akola", "अकोला"), ("Amravati", "अमरावती"),
    ("Yavatmal", "यवतमाळ"), ("Wardha", "वर्धा"), ("Gadchiroli", "गडचिरोली"), ("Chandrapur", "चंद्रपूर"), ("Gondia", "गोंदिया"),
    ("Ratnagiri", "रत्नागिरी"), ("Raigad", "रायगड"), ("Jalna", "जालना"), ("Parbhani", "परभणी"), ("Hingoli", "हिंगोली"),
]
TOPICS = [
    ("water supply", "पाणीपुरवठा", "पानी"), ("roads", "रस्ते", "सड़कें"), ("crop insurance", "पीक विमा", "फसल बीमा"),
    ("health", "आरोग्य", "स्वास्थ्य"), ("schools", "शाळा", "स्कूल"), ("drought", "दुष्काळ", "सूखा"), ("jobs", "रोजगार", "रोज़गार"),
    ("housing", "घरकुल", "आवास"), ("farmers", "शेतकरी", "किसान"), ("electricity", "वीज", "बिजली"), ("women", "महिला", "महिलाएँ"),
]
DIVISIONS = [("Pune", "पुणे"), ("Konkan", "कोकण"), ("Nashik", "नाशिक"), ("Nagpur", "नागपूर"), ("Amravati", "अमरावती")]

# {d}/{e} are districts, {t} a topic and {v} a division. Lines are grouped English, Marathi, Hindi.
PATTERNS: Dict[str, Tuple[List[str], List[str], List[str]]] = {
    "releases": (
        ["what happened in {d} this week", "latest from {d}", "anything new in {d} today", "what has the government announced for {d}",
         "what is going on in {d}", "tell me about recent events in {d}", "any updates on {t} in {d}", "what did the minister inaugurate in {d}",
         "how many press notes came out about {t}", "what is making headlines in {d}", "what are papers writing about {d}",
         "recent government work on {t}", "which programmes were held in {d} last month", "show me stories about {t}", "{d} hot topics",
         "give me the top stories of the day", "what did officials say about {t}", "catch me up on {d}"],
        ["{d} मध्ये काय घडले", "{d} मधील ताज्या घडामोडी", "{d} मध्ये आज काय नवीन", "शासनाने {d} साठी काय जाहीर केले", "{d} मध्ये काय चालू आहे",
         "{t} बाबत काय निर्णय झाले", "मंत्र्यांनी {d} मध्ये कशाचे उद्घाटन केले", "{t} विषयी किती पत्रके निघाली", "{d} चर्चेत कशामुळे आहे",
         "वर्तमानपत्रे {d} बद्दल काय लिहित आहेत", "आजच्या ठळक गोष्टी सांगा", "गेल्या महिन्यात {d} मध्ये कोणते कार्यक्रम झाले", "{t} संदर्भात अलीकडे काय झाले"],
        ["{d} में क्या हुआ", "{d} की ताज़ा ख़बर", "{d} में आज नया क्या है", "सरकार ने {d} के लिए क्या घोषणा की", "{d} में क्या चल रहा है",
         "{t} पर हाल में क्या फ़ैसला हुआ", "मंत्री ने {d} में किसका उद्घाटन किया", "अख़बार {d} के बारे में क्या लिख रहे हैं", "आज की बड़ी बातें बताओ",
         "पिछले महीने {d} में कौन से कार्यक्रम हुए", "{t} पर कितनी विज्ञप्तियाँ आईं"],
    ),
    "mood": (
        ["are people happy in {d}", "why are people angry in {d}", "how do citizens feel about {t}", "is the coverage of {d} negative",
         "what is upsetting people in {d}", "is the press friendly to us in {d}", "good or bad press on {t}", "what do people think of {t} in {d}",
         "how is public opinion in {d}", "how much criticism is there over {t}", "are the stories about {d} mostly bad", "is there resentment in {d}",
         "what are people complaining about in {d}", "do people like the work on {t}", "what is the feeling on the ground in {d}"],
        ["{d} मधील लोक खूश आहेत का", "{d} मध्ये लोक का नाराज आहेत", "{t} बद्दल लोकांना काय वाटते", "{d} बद्दलच्या बातम्या नकारात्मक आहेत का",
         "{d} मध्ये नागरिकांचा रोष कशाबद्दल आहे", "{t} वर टीका होते आहे का", "{d} मध्ये जनमत कसे आहे", "लोकांची भावना {d} मध्ये काय आहे",
         "{d} मध्ये असंतोष आहे का", "{t} बाबत लोक समाधानी आहेत का"],
        ["{d} के लोग खुश हैं क्या", "{d} में लोग नाराज़ क्यों हैं", "{t} को लेकर लोग क्या सोचते हैं", "{d} की कवरेज नकारात्मक है क्या",
         "{d} में जनता का मूड कैसा है", "{t} पर आलोचना हो रही है क्या", "{d} में जनता की राय कैसी है", "{d} में गुस्सा किस बात का है",
         "क्या लोग {t} से संतुष्ट हैं"],
    ),
    "profile": (
        ["how is {d} doing", "brief me on {d}", "where does {d} stand", "give me a picture of {d}", "tell me about {d} district", "how are things in {d}",
         "what should I know about {d} before a meeting", "is {d} doing well", "{d} report card", "how good is our work in {d}", "what is weak in {d}",
         "strengths and weaknesses of {d}", "summarise {d} for the collector", "what do our records say about {d}", "is anything in {d} worth raising",
         "what is the score of {d}", "how many points does {d} have", "{d} index right now", "overall rating of {d}"],
        ["{d} ची परिस्थिती कशी आहे", "{d} बद्दल थोडक्यात सांगा", "{d} कुठे उभा आहे", "{d} जिल्ह्याचा आढावा द्या", "{d} चे काम कसे चालले आहे",
         "बैठकीपूर्वी {d} बद्दल काय माहीत असावे", "{d} कुठे कमी पडतो", "{d} ची बलस्थाने कोणती", "आपल्या नोंदी {d} बद्दल काय सांगतात", "{d} चा गोषवारा द्या"],
        ["{d} का हाल कैसा है", "{d} के बारे में संक्षेप में बताइए", "{d} कहाँ खड़ा है", "{d} ज़िले की समीक्षा दीजिए", "{d} का काम कैसा चल रहा है",
         "बैठक से पहले {d} के बारे में क्या जानना चाहिए", "{d} कहाँ कमज़ोर है", "{d} की ताकत क्या है", "हमारे रिकॉर्ड {d} के बारे में क्या कहते हैं"],
    ),
    "trend": (
        ["is {d} getting better", "has {d} improved since last month", "is {d} going up or down", "how has {d} changed over the last two weeks",
         "did things get worse in {d}", "{d} progress over time", "is {d} slipping", "week by week picture of {d}", "has {d} been steady lately",
         "are we moving in the right direction in {d}", "how did {d} move in the last 14 days"],
        ["{d} सुधारतो आहे का", "गेल्या महिन्यापासून {d} मध्ये सुधारणा झाली का", "{d} वर जातो आहे की खाली", "मागील दोन आठवड्यांत {d} मध्ये काय बदल झाला",
         "{d} घसरत आहे का", "{d} ची आठवड्यानुसार प्रगती", "{d} स्थिर आहे का"],
        ["{d} सुधर रहा है क्या", "पिछले महीने से {d} में सुधार हुआ क्या", "{d} ऊपर जा रहा है या नीचे", "पिछले दो हफ़्तों में {d} कैसे बदला",
         "{d} पिछड़ रहा है क्या", "{d} की हफ़्तेवार प्रगति"],
    ),
    "ranking": (
        ["which districts are doing best", "who is at the bottom", "which district needs the most attention", "name the five weakest districts",
         "who is leading the state", "where should we focus first", "which districts are ahead of the rest", "list all districts from best to worst",
         "which district is number one", "who came last", "where are we doing badly", "best and worst districts", "which place is struggling the most"],
        ["कोणते जिल्हे सर्वात चांगले काम करत आहेत", "सर्वात मागे कोण आहे", "कोणत्या जिल्ह्याकडे सर्वाधिक लक्ष द्यावे", "पाच सर्वात कमकुवत जिल्हे सांगा",
         "राज्यात आघाडीवर कोण आहे", "आधी कुठे लक्ष द्यायचे", "पहिल्या क्रमांकावर कोणता जिल्हा आहे", "सगळे जिल्हे चांगल्यापासून वाईटापर्यंत सांगा"],
        ["कौन से ज़िले सबसे अच्छा कर रहे हैं", "सबसे पीछे कौन है", "किस ज़िले पर सबसे ज़्यादा ध्यान देना चाहिए", "पाँच सबसे कमज़ोर ज़िले बताओ",
         "राज्य में सबसे आगे कौन है", "पहले कहाँ ध्यान दें", "पहले नंबर पर कौन सा ज़िला है"],
    ),
    "neighbours": (
        ["which districts touch {d}", "what surrounds {d}", "who is next to {d}", "could trouble in {d} reach nearby districts", "districts around {d}",
         "what lies beside {d}", "if something goes wrong in {d} who else is affected", "which areas share a boundary with {d}", "places close to {d}"],
        ["{d} ला कोणते जिल्हे लागून आहेत", "{d} च्या आजूबाजूला काय आहे", "{d} च्या बाजूचे जिल्हे कोणते", "{d} मधील समस्या जवळच्या जिल्ह्यांत जाईल का",
         "{d} जवळ कोणते जिल्हे येतात", "{d} मध्ये काही झाले तर आणखी कोणावर परिणाम होईल"],
        ["{d} से कौन से ज़िले सटे हैं", "{d} के आसपास क्या है", "{d} के बगल में कौन सा ज़िला है", "{d} की परेशानी पास के ज़िलों तक जाएगी क्या",
         "{d} के नज़दीक कौन से ज़िले हैं", "{d} में कुछ हुआ तो और किस पर असर पड़ेगा"],
    ),
    "forecast": (
        ["what will happen in {d} in the next few hours", "what should we expect in {d} tomorrow", "will the situation in {d} get worse",
         "how will {d} look tonight", "is trouble coming in {d}", "what is likely in {d} next", "will tension rise in {d}", "early warning for {d}",
         "what are the chances of a crisis in {d}"],
        ["पुढील काही तासांत {d} मध्ये काय होईल", "उद्या {d} मध्ये काय अपेक्षित आहे", "{d} मधील परिस्थिती बिघडेल का", "{d} मध्ये तणाव वाढेल का",
         "{d} साठी पूर्वसूचना द्या", "{d} मध्ये संकट येण्याची शक्यता किती"],
        ["अगले कुछ घंटों में {d} में क्या होगा", "कल {d} में क्या उम्मीद करें", "{d} की स्थिति बिगड़ेगी क्या", "{d} में तनाव बढ़ेगा क्या",
         "{d} के लिए पहले से चेतावनी दीजिए", "{d} में संकट की संभावना कितनी है"],
    ),
    "rumours": (
        ["what false stories are going around in {d}", "is the viral message about {t} true", "what still needs to be checked", "any misleading posts about {t}",
         "which claims are we still working on", "is someone spreading lies in {d}", "is this whatsapp forward real", "what wrong information is circulating",
         "which false claims have not been answered", "is the video from {d} genuine"],
        ["{d} मध्ये कोणत्या खोट्या गोष्टी पसरत आहेत", "{t} बद्दलचा व्हायरल संदेश खरा आहे का", "अजून काय तपासायचे बाकी आहे", "{t} बाबत दिशाभूल करणाऱ्या पोस्ट आहेत का",
         "कोणी चुकीची माहिती पसरवत आहे का", "हा व्हॉट्सअ‍ॅप संदेश खरा आहे का", "कोणत्या खोट्या दाव्यांना उत्तर दिलेले नाही"],
        ["{d} में कौन सी झूठी बातें फैल रही हैं", "{t} वाला वायरल मैसेज सच है क्या", "अभी क्या जाँचना बाकी है", "{t} पर भ्रामक पोस्ट हैं क्या",
         "कोई ग़लत जानकारी फैला रहा है क्या", "यह व्हाट्सऐप मैसेज असली है क्या", "किन झूठे दावों का जवाब नहीं दिया गया"],
    ),
    "division": (
        ["how is the {v} region doing", "sum up {v} region", "which part of the state is strongest, {v} or others", "{v} region as a whole",
         "average for all districts under {v} commissioner", "how are the districts under {v} together"],
        ["{v} प्रदेशाची एकूण परिस्थिती", "{v} आयुक्तांखालील जिल्हे एकत्र कसे आहेत", "संपूर्ण {v} भागाचा आढावा", "{v} परिक्षेत्राची सरासरी"],
        ["{v} क्षेत्र की कुल स्थिति", "{v} आयुक्त के सभी ज़िले मिलाकर कैसे हैं", "पूरे {v} इलाके का सार", "{v} क्षेत्र का औसत"],
    ),
    "other": (
        ["will it rain in {d} tomorrow", "bus timings from {d} to {e}", "best hotel in {d}", "write a poem about {d}", "who will win the election in {d}",
         "what is the population of {d}", "cricket score today", "good morning", "good evening", "how are you", "thank you so much", "who are you", "what can you do", "tell me a joke",
         "price of onions in {d}", "phone number of the collector of {d}", "which film is playing in {d}", "how do I cook misal", "what is 25 times 4",
         "how far is {d} from {e}", "doctor near me in {d}", "translate this to French", "gold rate in {d}", "history of {d} fort", "when does the train leave {d}"],
        ["उद्या {d} मध्ये पाऊस पडेल का", "{d} ते {e} बस किती वाजता आहे", "{d} मधील चांगले हॉटेल", "{d} वर कविता लिहा", "{d} मध्ये निवडणूक कोण जिंकेल",
         "{d} ची लोकसंख्या किती", "आजचा क्रिकेट स्कोअर", "राम राम", "धन्यवाद", "तू कोण आहेस", "एक विनोद सांग", "{d} मध्ये कांद्याचा भाव काय",
         "{d} मध्ये कोणता चित्रपट लागला आहे", "{d} ते {e} किती अंतर आहे", "{d} किल्ल्याचा इतिहास", "{d} मध्ये सोन्याचा दर", "मिसळ कशी बनवायची"],
        ["कल {d} में बारिश होगी क्या", "{d} से {e} की बस कितने बजे है", "{d} में अच्छा होटल", "{d} पर कविता लिखो", "{d} में चुनाव कौन जीतेगा",
         "{d} की जनसंख्या कितनी है", "आज का क्रिकेट स्कोर", "नमस्ते", "धन्यवाद", "तुम कौन हो", "एक चुटकुला सुनाओ", "{d} में प्याज़ का भाव",
         "{d} में कौन सी फ़िल्म लगी है", "{d} से {e} कितनी दूर है", "{d} के किले का इतिहास", "मिसल कैसे बनाते हैं"],
    ),
}
PATTERNS["verified"] = (
    ["how much of the news from {d} is confirmed", "what part of the {d} coverage has been checked", "how many {d} stories turned out to be true",
     "is most of the news about {t} confirmed", "what fraction of reports from {d} are reliable", "how many headlines on {t} are still unchecked",
     "how trustworthy is the news from {d}", "confirmed versus unconfirmed news in {d}", "how many articles passed the check in {d}",
     "what portion of stories on {t} is authentic", "count of checked news in {d}", "how much of what the papers wrote on {d} is right"],
    ["{d} मधील किती बातम्या खऱ्या निघाल्या", "{d} च्या बातम्यांपैकी किती तपासल्या", "{t} बद्दलच्या किती बातम्यांची खात्री झाली",
     "{d} मधील बातम्या कितपत विश्वासार्ह आहेत", "{d} मधील तपासलेल्या बातम्यांचे प्रमाण", "{d} मधील किती वृत्तांची पुष्टी झाली"],
    ["{d} की कितनी खबरें सही निकलीं", "{d} की कितनी खबरों की जाँच हुई", "{t} पर कितनी खबरें पक्की हैं", "{d} की खबरें कितनी भरोसेमंद हैं",
     "{d} में जाँची हुई खबरों का हिस्सा", "{d} की कितनी खबरों की पुष्टि हुई"],
)

# Hindi and Marathi typed in Latin letters, in that order.
ROMAN_PATTERNS: Dict[str, Tuple[List[str], List[str]]] = {
    "releases": (
        ["{d} me kya hua", "{d} me aaj naya kya hai", "sarkar ne {d} ke liye kya elaan kiya", "{d} ki taza khabar", "{t} par kya faisla hua",
         "mantri ne {d} me kiska udghatan kiya", "{d} prashasan ne kya jari kiya", "is hafte {d} me kya hone wala hai", "{t} ke bare me akhbar kya likh rahe hai",
         "pichle mahine {d} me kaunse karyakram hue", "{d} ki badi khabre batao"],
        ["{d} madhe kay ghadla", "{d} madhe aaj navin kay", "shasanane {d} sathi kay jahir kela", "{d} chya tajya batmya", "{t} babat kay nirnay zala",
         "mantryani {d} madhe kashache udghatan kele", "{d} prashasanane konti suchana kadhli", "ya athavdyat {d} madhe kay honar ahe",
         "{t} baddal vartamanpatre kay lihit ahet", "{d} madhil sohale ani karyakram"],
    ),
    "mood": (
        ["{d} ke log khush hai kya", "{d} me log naraz kyu hai", "{t} ko lekar log kya sochte hai", "{d} me janta ka mood kaisa hai", "{d} me kis baat ka gussa hai",
         "{t} par log kya bol rahe hai", "{d} walon ki rai kya hai", "log {t} se pareshan hai kya", "{d} me mahaul kaisa hai", "{d} ki janta kya chahti hai"],
        ["{d} madhil lok khush ahet ka", "{d} madhe lok naraj ka ahet", "{t} baddal lokanna kay vatte", "{d} madhe vatavaran kase ahe", "{d} madhe kasha varun rag ahe",
         "{t} var lok kay boltat", "{d} karanche mat kay ahe", "lok {t} mule trast ahet ka", "{d} madhe asantosh ahe ka", "samanya manus {d} madhe samadhani ahe ka"],
    ),
    "profile": (
        ["{d} ka haal kaisa hai", "{d} ke bare me batao", "{d} kaha khada hai", "{d} zile ki puri jankari do", "{d} me sab thik hai kya", "{d} ka report card",
         "{d} kaha kamzor hai", "meeting se pehle {d} ke bare me kya janna chahiye",
         "{d} ka score kitna hai", "{d} ko kitne number mile", "{d} ki abhi kya sthiti hai"],
        ["{d} chi paristhiti kashi ahe", "{d} baddal thodkyat sanga", "{d} kuthe ubha ahe", "{d} jilhyacha adhava dya", "{d} madhe sagla thik ahe ka",
         "{d} kuthe kami padto", "{d} che report card", "baithakiadhi {d} baddal kay mahit asave",
         "{d} cha score kiti ahe", "{d} la kiti gun milale", "{d} chi ekandar sthiti sanga"],
    ),
    "trend": (
        ["{d} sudhar raha hai kya", "{d} upar ja raha hai ya niche", "{d} pichhad raha hai kya", "pichle mahine se {d} me sudhar hua kya", "{d} ki halat bigad rahi hai kya",
         "{d} aage badh raha hai ya piche", "pichle do hafte me {d} kaisa chala"],
        ["{d} sudharto ahe ka", "{d} var jatoy ki khali", "{d} ghasrat ahe ka", "gelya mahinyapasun {d} madhe sudharna zali ka", "{d} chi pragati kashi suru ahe",
         "{d} pudhe jatoy ki mage", "gelya don athavdyat {d} kasa hota"],
    ),
    "ranking": (
        ["kaunsa zila sabse aage hai", "sabse piche kaun hai", "kis zile par sabse zyada dhyan dena hai", "sabse kamzor zile batao", "pehle number par kaun hai",
         "kaun sa zila sabse kharab kar raha hai", "sabhi zilon ki list ache se bure tak", "top panch zile"],
        ["konta jilha sarvat pudhe ahe", "sarvat mage kon ahe", "kontya jilhyakade jast laksh dyave", "sarvat kamkuvat jilhe sanga", "pahilya number var kon ahe",
         "konta jilha vait kam kartoy", "talache jilhe konte", "sarva jilhyanchi yadi changlya pasun vait paryant"],
    ),
    "neighbours": (
        ["{d} se kaun se zile sate hai", "{d} ke aas paas kya hai", "{d} ke bagal me kaunsa zila hai", "{d} ki seema kisse lagti hai", "{d} ke nazdeek kaun se zile"],
        ["{d} la konte jilhe lagun ahet", "{d} chya ajubajula kay ahe", "{d} la chiktun konte jilhe", "{d} chi seema konala lagte", "{d} javal konte jilhe yetat"],
    ),
    "forecast": (
        ["agle kuch ghanto me {d} me kya hoga", "kal {d} me kya ummeed kare", "{d} ki sthiti bigdegi kya", "{d} me tanav badhega kya", "{d} me sankat aa sakta hai kya"],
        ["pudhchya kahi tasat {d} madhe kay hoil", "udya {d} madhe kay hou shakta", "{d} madhli paristhiti bighdel ka", "{d} madhe tanav vadhel ka", "{d} madhe sankat yeil ka"],
    ),
    "rumours": (
        ["{d} me kaunsi jhuthi baat fail rahi hai", "ye whatsapp message sach hai kya", "{t} wala viral message asli hai kya", "koi galat jankari faila raha hai kya",
         "{d} me kitni galat khabron ki jaanch baki hai", "kaun se jhuthe daave abhi baki hai", "{d} ka video asli hai ya nakli"],
        ["{d} madhe kontya khotya goshti pasrat ahet", "ha whatsapp message khara ahe ka", "{t} baddalcha viral message khara ahe ka", "koni chukichi mahiti pasravat ahe ka",
         "{d} madhe kiti khote dave baki ahet", "{d} cha video khara ki khota", "ajun kashachi tapasni baki ahe"],
    ),
    "division": (
        ["{v} vibhag kaisa chal raha hai", "pure {v} ilake ka haal", "{v} commissioner ke sab zile milakar kaise hai"],
        ["{v} vibhagachi paristhiti", "sampurna {v} vibhag kasa ahe", "{v} ayuktankhalil jilhe ekatra kase ahet"],
    ),
    "verified": (
        ["{d} ki kitni khabar pakki hai", "{d} ki khabro me se kitni sahi nikli", "{t} par kitni khabar sach hai", "{d} ki khabar kitni bharosemand hai",
         "{d} me kitni khabro ki jaanch ho chuki hai", "kitne percent news ki pushti hui {d} me", "{d} ki khabro ka kitna hissa sahi hai"],
        ["{d} chya kiti batmya kharya nighalya", "{d} chya batmyanpaiki kiti tapaslya", "{t} baddal kiti batmya kharya ahet", "{d} chya batmya kitpat vishwasarh ahet",
         "{d} madhe kiti batmyanchi khatri zali", "pushti zalelya batmyanche praman {d}", "{d} chya kiti takke batmya barobar ahet"],
    ),
    "other": (
        ["kal {d} me barish hogi kya", "{d} se {e} ki bus kab hai", "{d} me accha hotel batao", "misal kaise banate hai", "{d} ka mausam kaisa hai", "aaj ka cricket score",
         "{d} me biryani kaha milegi", "{d} ki aabadi kitni hai", "ek joke sunao", "train kitne baje hai", "{d} me doctor ka number", "sone ka bhav kya hai", "kaun si film lagi hai {d} me"],
        ["udya {d} madhe paus padel ka", "{d} te {e} bus kiti vajta ahe", "{d} madhe changla hotel sanga", "misal kashi karaychi", "{d} che havaman kase ahe",
         "aajcha cricket score", "{d} chi loksankhya kiti", "ek vinod sanga", "train kiti vajta ahe", "{d} madhe doctor cha number", "sonyacha bhav kay ahe", "{d} madhe konta chitrapat lagla ahe"],
    ),
}
ROMAN_TOPICS = [
    ("pani", "pani"), ("sadak", "raste"), ("fasal bima", "pik vima"), ("swasthya", "arogya"), ("school", "shala"), ("sukha", "dushkal"), ("rozgar", "rojgar"),
    ("awas", "gharkul"), ("kisan", "shetkari"), ("bijli", "vij"), ("mahila", "mahila"),
]
LABELS = list(PATTERNS)


def misspell(text: str, rng: random.Random) -> str:
    """Drop, double, swap or replace a letter in some words, the way hurried typing does."""
    words = text.split()
    for at in rng.sample(range(len(words)), k=min(len(words), rng.choice((1, 1, 2, 3)))):
        word = words[at]
        if len(word) < 4 or not word.isascii() or not word.isalpha():
            continue
        spot = rng.randrange(1, len(word) - 1)
        words[at] = rng.choice((
            word[:spot] + word[spot + 1:], word[:spot] + word[spot] + word[spot:], word[:spot] + word[spot + 1] + word[spot] + word[spot + 2:],
            word[:spot] + rng.choice("aeiou") + word[spot + 1:],
        ))
    return " ".join(words)


def practice_questions(per_label: int, seed: int) -> List[Tuple[str, str, str]]:
    """Return (question, label, pattern). The pattern lets validation hold out whole phrasings."""
    rng, rows = random.Random(seed), set()
    for label, languages in PATTERNS.items():
        for _ in range(per_label):
            language = rng.randrange(5)
            pattern = rng.choice(languages[language] if language < 3 else ROMAN_PATTERNS[label][language - 3])
            first, second = rng.sample(DISTRICTS, 2)
            local = 1 if language in (1, 2) else 0
            topic = rng.choice(TOPICS)[language] if language < 3 else rng.choice(ROMAN_TOPICS)[language - 3]
            text = pattern.format(d=first[local], e=second[local], t=topic, v=rng.choice(DIVISIONS)[local])
            if local == 0 and rng.random() < 0.4:
                text = misspell(text, rng)
            # The server sorts the normalized wording, or the officer's own when the normalizer is off.
            rows.add((normalize_question(text).text if rng.random() < 0.7 else text, label, pattern))
    return sorted(rows)


class Embedder:
    def __init__(self, folder: Path):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        self.tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
        self.tokenizer.enable_truncation(128)
        self.tokenizer.enable_padding(pad_id=1, pad_token="<pad>")
        options = ort.SessionOptions()
        options.intra_op_num_threads = 4
        self.session = ort.InferenceSession(str(folder / "model.onnx"), options, providers=["CPUExecutionProvider"])

    def __call__(self, texts: List[str]) -> np.ndarray:
        rows, names = [], {item.name for item in self.session.get_inputs()}
        for start in range(0, len(texts), 32):
            batch = self.tokenizer.encode_batch([f"query: {text}" for text in texts[start:start + 32]])
            mask = np.array([item.attention_mask for item in batch], dtype=np.int64)
            feed = {"input_ids": np.array([item.ids for item in batch], dtype=np.int64), "attention_mask": mask}
            if "token_type_ids" in names:
                feed["token_type_ids"] = np.zeros_like(mask)
            hidden = self.session.run(None, feed)[0]
            pooled = hidden if hidden.ndim == 2 else (hidden * mask[..., None]).sum(1) / mask.sum(1, keepdims=True)
            rows.append(pooled / np.linalg.norm(pooled, axis=1, keepdims=True))
        return np.concatenate(rows)


def main() -> None:
    from sklearn.linear_model import LogisticRegression
    from sklearn.model_selection import GroupKFold, cross_val_score

    parser = argparse.ArgumentParser()
    parser.add_argument("--embeddings", type=Path, required=True)
    parser.add_argument("--test", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--per-label", type=int, default=700)
    args = parser.parse_args()

    rows, tests = practice_questions(args.per_label, seed=7), json.loads(args.test.read_text(encoding="utf-8"))
    seen = {row[0].lower() for row in rows}
    assert not [item for item in tests if item["query"].lower() in seen], "a test question is also a practice question"
    embed = Embedder(args.embeddings)
    x, y = embed([row[0] for row in rows]), np.array([row[1] for row in rows])
    scores = {}
    for strength in (3, 10, 30, 100):
        model = LogisticRegression(alpha=1 / strength, max_iter=2000, class_weight="balanced")
        scores[strength] = cross_val_score(model, x, y, groups=[row[2] for row in rows], cv=GroupKFold(5)).mean()
    best = max(scores, key=scores.get)
    model = LogisticRegression(alpha=1 / best, max_iter=2000, class_weight="balanced").fit(x, y)
    print(len(rows), "practice questions; unseen phrasing accuracy", {key: round(value, 3) for key, value in scores.items()})

    probabilities = model.predict_proba(embed([item["query"] for item in tests]))
    guesses, sure, truth = model.classes_[probabilities.argmax(1)], probabilities.max(1), np.array([item["label"] for item in tests])
    print("test accuracy", round(float((guesses == truth).mean()), 3), "of", len(tests))
    for limit in (0.3, 0.4, 0.5, 0.6, 0.7, 0.8):
        kept = sure >= limit
        print(f"  sure >= {limit}: answers {kept.mean():.0%}, right {(guesses == truth)[kept].mean():.0%}")
    for item, guess, value in zip(tests, guesses, sure):
        if guess != item["label"]:
            print(f"  wrong {value:.2f} {item['label']} -> {guess}: {item['query']}")

    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "sorter.json").write_text(json.dumps({
        "embedding_model": json.loads((args.embeddings / "manifest.json").read_text())["sha256"]["model.onnx"],
        "labels": model.classes_.tolist(), "weights": np.round(model.coef_, 5).tolist(), "bias": np.round(model.intercept_, 5).tolist(),
    }))


if __name__ == "__main__":
    main()
