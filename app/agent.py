"""Conversation agent (M3 + M6).

Deterministic multilingual state machine, by design:
  * automated tests check exact structured outcomes in English,
    Hinglish, Hindi script and Tamil -- a rule engine is testable,
  * no customer PII ever leaves our server to a third-party LLM,
  * cost per rescued shipment is ~Rs 0 (finance asked for < Rs 10),
  * it can never invent a refund/discount promise.
Flow per outcome: collect -> confirm back -> only then write to TMS.
"""
import re
from datetime import date, timedelta
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")

LANGS = ("en", "hinglish", "hi", "ta")

# ---------------------------------------------------------------- texts
T = {
    "greet_reason": {
        "CUSTOMER_NOT_REACHABLE": {
            "en": "Hello {name}, this is Dellivery about your {brand} order ({awb}). Our courier could not reach you today. Would you like us to come again? Please tell me a day and time, for example: tomorrow morning.",
            "hinglish": "Hello {name}, main Dellivery se hoon, aapke {brand} order ({awb}) ke baare mein. Aaj courier aap tak nahi pahunch paya. Kya hum dobara aayein? Din aur time bata dijiye, jaise: kal subah.",
            "hi": "नमस्ते {name}, मैं Dellivery से हूँ, आपके {brand} ऑर्डर ({awb}) के बारे में। आज कूरियर आप तक नहीं पहुँच पाया। क्या हम दोबारा आएँ? दिन और समय बता दीजिए, जैसे: कल सुबह।",
            "ta": "வணக்கம் {name}, நான் Dellivery-யிலிருந்து, உங்கள் {brand} ஆர்டர் ({awb}) பற்றி. இன்று கூரியர் உங்களை அடைய முடியவில்லை. மீண்டும் வரலாமா? நாள் மற்றும் நேரம் சொல்லுங்கள், எ.கா: நாளை காலை.",
        },
        "FUTURE_DELIVERY_REQUESTED": {
            "en": "Hello {name}, this is Dellivery about your {brand} order ({awb}). You asked us to come later. Which day and time suits you? For example: tomorrow evening.",
            "hinglish": "Hello {name}, main Dellivery se hoon, aapke {brand} order ({awb}) ke baare mein. Aapne baad mein aane ko kaha tha. Kaunsa din aur time theek rahega? Jaise: kal shaam.",
            "hi": "नमस्ते {name}, मैं Dellivery से हूँ, आपके {brand} ऑर्डर ({awb}) के बारे में। आपने बाद में आने को कहा था। कौन सा दिन और समय ठीक रहेगा? जैसे: कल शाम।",
            "ta": "வணக்கம் {name}, நான் Dellivery-யிலிருந்து, உங்கள் {brand} ஆர்டர் ({awb}) பற்றி. பின்னர் வரச் சொன்னீர்கள். எந்த நாள், எந்த நேரம் சரியாக இருக்கும்? எ.கா: நாளை மாலை.",
        },
        "ADDRESS_ISSUE": {
            "en": "Hello {name}, this is Dellivery about your {brand} order ({awb}). Our courier could not find your address. Please send the correct address with house number, a nearby landmark, and the 6-digit pincode.",
            "hinglish": "Hello {name}, main Dellivery se hoon, aapke {brand} order ({awb}) ke baare mein. Courier ko aapka address nahi mila. Sahi address bhej dijiye — house number, paas ka landmark, aur 6-digit pincode.",
            "hi": "नमस्ते {name}, मैं Dellivery से हूँ, आपके {brand} ऑर्डर ({awb}) के बारे में। कूरियर को आपका पता नहीं मिला। सही पता भेज दीजिए — घर का नंबर, पास का लैंडमार्क, और 6 अंकों का पिनकोड।",
            "ta": "வணக்கம் {name}, நான் Dellivery-யிலிருந்து, உங்கள் {brand} ஆர்டர் ({awb}) பற்றி. கூரியருக்கு உங்கள் முகவரி கிடைக்கவில்லை. சரியான முகவரியை அனுப்புங்கள் — வீட்டு எண், அருகிலுள்ள அடையாளம், 6 இலக்க பின்கோடு.",
        },
        "COD_NOT_READY": {
            "en": "Hello {name}, this is Dellivery about your {brand} order ({awb}). The cash was not ready today. You can switch to online payment — we will send a payment link — or tell me a new day and time for delivery.",
            "hinglish": "Hello {name}, main Dellivery se hoon, aapke {brand} order ({awb}) ke baare mein. Aaj cash ready nahi tha. Aap online payment kar sakte hain — hum payment link bhej denge — ya delivery ke liye naya din aur time bata dijiye.",
            "hi": "नमस्ते {name}, मैं Dellivery से हूँ, आपके {brand} ऑर्डर ({awb}) के बारे में। आज नकद तैयार नहीं था। आप ऑनलाइन भुगतान कर सकते हैं — हम भुगतान लिंक भेज देंगे — या डिलीवरी के लिए नया दिन और समय बता दीजिए।",
            "ta": "வணக்கம் {name}, நான் Dellivery-யிலிருந்து, உங்கள் {brand} ஆர்டர் ({awb}) பற்றி. இன்று பணம் தயாராக இல்லை. ஆன்லைனில் செலுத்தலாம் — கட்டண இணைப்பு அனுப்புவோம் — அல்லது புதிய நாள் மற்றும் நேரம் சொல்லுங்கள்.",
        },
        "CUSTOMER_REFUSED": {
            "en": "Hello {name}, this is Dellivery about your {brand} order ({awb}). The delivery was refused today. Would you like us to deliver it on another day, or should we return it?",
            "hinglish": "Hello {name}, main Dellivery se hoon, aapke {brand} order ({awb}) ke baare mein. Aaj delivery mana ho gayi. Kya hum kisi aur din deliver karein, ya wapas bhej dein?",
            "hi": "नमस्ते {name}, मैं Dellivery से हूँ, आपके {brand} ऑर्डर ({awb}) के बारे में। आज डिलीवरी मना हो गई। क्या हम किसी और दिन डिलीवर करें, या वापस भेज दें?",
            "ta": "வணக்கம் {name}, நான் Dellivery-யிலிருந்து, உங்கள் {brand} ஆர்டர் ({awb}) பற்றி. இன்று டெலிவரி மறுக்கப்பட்டது. வேறு நாளில் கொண்டு வரலாமா, அல்லது திருப்பி அனுப்பலாமா?",
        },
    },
    "ask_slot": {
        "en": "Which time suits you — morning, afternoon, or evening?",
        "hinglish": "Kaunsa time theek rahega — subah, dopahar, ya shaam?",
        "hi": "कौन सा समय ठीक रहेगा — सुबह, दोपहर, या शाम?",
        "ta": "எந்த நேரம் சரியாக இருக்கும் — காலை, மதியம், அல்லது மாலை?",
    },
    "ask_day": {
        "en": "Which day should we come — today, tomorrow, or day after tomorrow?",
        "hinglish": "Kaunse din aayein — aaj, kal, ya parso?",
        "hi": "किस दिन आएँ — आज, कल, या परसों?",
        "ta": "எந்த நாளில் வரலாம் — இன்று, நாளை, அல்லது நாளை மறுநாள்?",
    },
    "ask_address": {
        "en": "Please send the correct address with house number, a nearby landmark, and the 6-digit pincode.",
        "hinglish": "Sahi address bhej dijiye — house number, paas ka landmark, aur 6-digit pincode.",
        "hi": "सही पता भेज दीजिए — घर का नंबर, पास का लैंडमार्क, और 6 अंकों का पिनकोड।",
        "ta": "சரியான முகவரியை அனுப்புங்கள் — வீட்டு எண், அருகிலுள்ள அடையாளம், 6 இலக்க பின்கோடு.",
    },
    "bad_pincode": {
        "en": "That pincode looks incomplete. Please send the correct 6-digit pincode.",
        "hinglish": "Ye pincode adhoora lag raha hai. Sahi 6-digit pincode bhej dijiye.",
        "hi": "यह पिनकोड अधूरा लग रहा है। सही 6 अंकों का पिनकोड भेज दीजिए।",
        "ta": "இந்த பின்கோடு முழுமையாக இல்லை. சரியான 6 இலக்க பின்கோடை அனுப்புங்கள்.",
    },
    "unserviceable_pincode": {
        "en": "Sorry, we do not deliver to pincode {pincode} yet. Please check and send the correct pincode.",
        "hinglish": "Sorry, pincode {pincode} par abhi hamari delivery nahi hai. Sahi pincode check karke bhej dijiye.",
        "hi": "माफ़ कीजिए, पिनकोड {pincode} पर अभी हमारी डिलीवरी नहीं है। सही पिनकोड देखकर भेज दीजिए।",
        "ta": "மன்னிக்கவும், பின்கோடு {pincode}-க்கு இன்னும் டெலிவரி இல்லை. சரியான பின்கோடை அனுப்புங்கள்.",
    },
    "confirm_reattempt": {
        "en": "Please confirm: we will deliver again on {date} in the {slot}. Reply YES to confirm.",
        "hinglish": "Confirm kar dijiye: hum {date} ko {slot} mein dobara delivery karenge. Confirm karne ke liye HAAN likhiye.",
        "hi": "कृपया पुष्टि कीजिए: हम {date} को {slot} में दोबारा डिलीवरी करेंगे। पुष्टि के लिए हाँ लिखिए।",
        "ta": "உறுதிப்படுத்துங்கள்: {date} அன்று {slot} மீண்டும் டெலிவரி செய்வோம். உறுதிப்படுத்த ஆம் என்று எழுதுங்கள்.",
    },
    "confirm_address": {
        "en": "Please confirm the new address: {line1}, landmark {landmark}, pincode {pincode}. Reply YES to confirm.",
        "hinglish": "Naya address confirm kar dijiye: {line1}, landmark {landmark}, pincode {pincode}. Confirm karne ke liye HAAN likhiye.",
        "hi": "नया पता पुष्टि कीजिए: {line1}, लैंडमार्क {landmark}, पिनकोड {pincode}। पुष्टि के लिए हाँ लिखिए।",
        "ta": "புதிய முகவரியை உறுதிப்படுத்துங்கள்: {line1}, அடையாளம் {landmark}, பின்கோடு {pincode}. உறுதிப்படுத்த ஆம் என்று எழுதுங்கள்.",
    },
    "confirm_prepaid": {
        "en": "Please confirm: we will switch this order to online payment and send you the payment link. Reply YES to confirm.",
        "hinglish": "Confirm kar dijiye: hum is order ko online payment par kar denge aur payment link bhej denge. Confirm karne ke liye HAAN likhiye.",
        "hi": "कृपया पुष्टि कीजिए: हम इस ऑर्डर को ऑनलाइन भुगतान पर कर देंगे और भुगतान लिंक भेज देंगे। पुष्टि के लिए हाँ लिखिए।",
        "ta": "உறுதிப்படுத்துங்கள்: இந்த ஆர்டரை ஆன்லைன் கட்டணமாக மாற்றி கட்டண இணைப்பு அனுப்புவோம். உறுதிப்படுத்த ஆம் என்று எழுதுங்கள்.",
    },
    "confirm_rto": {
        "en": "Please confirm: we will return this order to the brand. Reply YES to confirm.",
        "hinglish": "Confirm kar dijiye: hum ye order brand ko wapas bhej denge. Confirm karne ke liye HAAN likhiye.",
        "hi": "कृपया पुष्टि कीजिए: हम यह ऑर्डर ब्रांड को वापस भेज देंगे। पुष्टि के लिए हाँ लिखिए।",
        "ta": "உறுதிப்படுத்துங்கள்: இந்த ஆர்டரை பிராண்டுக்கு திருப்பி அனுப்புவோம். உறுதிப்படுத்த ஆம் என்று எழுதுங்கள்.",
    },
    "done_reattempt": {
        "en": "Done. Your delivery is scheduled again on {date} in the {slot}. Thank you!",
        "hinglish": "Ho gaya. Aapki delivery {date} ko {slot} mein phir se scheduled hai. Dhanyavaad!",
        "hi": "हो गया। आपकी डिलीवरी {date} को {slot} में फिर से तय है। धन्यवाद!",
        "ta": "முடிந்தது. உங்கள் டெலிவரி {date} அன்று {slot} மீண்டும் திட்டமிடப்பட்டுள்ளது. நன்றி!",
    },
    "done_address": {
        "en": "Done. We have updated your address to {line1}, landmark {landmark}, pincode {pincode}. The courier will try again. Thank you!",
        "hinglish": "Ho gaya. Humne aapka address update kar diya hai: {line1}, landmark {landmark}, pincode {pincode}. Courier dobara try karega. Dhanyavaad!",
        "hi": "हो गया। हमने आपका पता अपडेट कर दिया है: {line1}, लैंडमार्क {landmark}, पिनकोड {pincode}। कूरियर दोबारा कोशिश करेगा। धन्यवाद!",
        "ta": "முடிந்தது. உங்கள் முகவரி புதுப்பிக்கப்பட்டது: {line1}, அடையாளம் {landmark}, பின்கோடு {pincode}. கூரியர் மீண்டும் முயற்சிப்பார். நன்றி!",
    },
    "done_prepaid": {
        "en": "Done. We have switched your order to online payment. The payment link will be sent to you shortly. Thank you!",
        "hinglish": "Ho gaya. Humne aapka order online payment par kar diya hai. Payment link jald hi bhej diya jayega. Dhanyavaad!",
        "hi": "हो गया। हमने आपका ऑर्डर ऑनलाइन भुगतान पर कर दिया है। भुगतान लिंक जल्द ही भेज दिया जाएगा। धन्यवाद!",
        "ta": "முடிந்தது. உங்கள் ஆர்டர் ஆன்லைன் கட்டணமாக மாற்றப்பட்டது. கட்டண இணைப்பு விரைவில் அனுப்பப்படும். நன்றி!",
    },
    "done_rto": {
        "en": "Done. We will return this order to the brand. Sorry for the trouble, and thank you for telling us.",
        "hinglish": "Ho gaya. Hum ye order brand ko wapas bhej denge. Pareshani ke liye sorry, aur batane ke liye dhanyavaad.",
        "hi": "हो गया। हम यह ऑर्डर ब्रांड को वापस भेज देंगे। परेशानी के लिए माफ़ कीजिए, और बताने के लिए धन्यवाद।",
        "ta": "முடிந்தது. இந்த ஆர்டரை பிராண்டுக்கு திருப்பி அனுப்புவோம். சிரமத்திற்கு மன்னிக்கவும், தெரிவித்ததற்கு நன்றி.",
    },
    "confirm_mismatch": {
        "en": "I am sorry, that is our mistake. Please confirm: we will arrange the return pickup and tell the courier the actual item you received, so it matches at your door. Reply YES to confirm.",
        "hinglish": "Sorry, ye hamari galti hai. Confirm kar dijiye: hum return pickup arrange karenge aur courier ko batayenge ki aapko asal mein kya mila, taaki door par match ho jaye. Confirm karne ke liye HAAN likhiye.",
        "hi": "माफ़ कीजिए, यह हमारी गलती है। कृपया पुष्टि कीजिए: हम वापसी पिकअप तय करेंगे और कूरियर को बताएँगे कि आपको असल में क्या मिला, ताकि दरवाज़े पर मिलान हो जाए। पुष्टि के लिए हाँ लिखिए।",
        "ta": "மன்னிக்கவும், இது எங்கள் தவறு. உறுதிப்படுத்துங்கள்: திருப்பி எடுக்க ஏற்பாடு செய்து, உங்களுக்கு உண்மையில் கிடைத்ததை கூரியரிடம் சொல்வோம். உறுதிப்படுத்த ஆம் என்று எழுதுங்கள்.",
    },
    "done_mismatch": {
        "en": "Done. Your return pickup is arranged with the correct item details for the courier. Sorry again for the trouble.",
        "hinglish": "Ho gaya. Aapka return pickup sahi item details ke saath arrange ho gaya hai, courier ko bata diya hai. Pareshani ke liye phir se sorry.",
        "hi": "हो गया। आपकी वापसी पिकअप सही वस्तु विवरण के साथ तय हो गई है, कूरियर को बता दिया है। परेशानी के लिए फिर से माफ़ कीजिए।",
        "ta": "முடிந்தது. சரியான பொருள் விவரங்களுடன் திருப்பி எடுக்க ஏற்பாடு செய்யப்பட்டது. சிரமத்திற்கு மீண்டும் மன்னிக்கவும்.",
    },
    "opted_out": {
        "en": "You have been opted out. We will not message you again. Sorry for the disturbance.",
        "hinglish": "Aapko opt-out kar diya gaya hai. Hum aapko dobara message nahi karenge. Pareshani ke liye sorry.",
        "hi": "आपको ऑप्ट-आउट कर दिया गया है। हम आपको दोबारा संदेश नहीं भेजेंगे। परेशानी के लिए माफ़ कीजिए।",
        "ta": "நீங்கள் விலகிவிட்டீர்கள். இனி உங்களுக்கு செய்தி அனுப்ப மாட்டோம். தொந்தரவுக்கு மன்னிக்கவும்.",
    },
    "close_politely": {
        "en": "I am sorry for the trouble. I will close this chat now. If you need help, our support team can assist you. Take care.",
        "hinglish": "Pareshani ke liye sorry. Main ye chat ab band kar raha hoon. Agar madad chahiye to hamari support team madad karegi. Dhyaan rakhiye.",
        "hi": "परेशानी के लिए माफ़ कीजिए। मैं यह चैट अब बंद कर रहा हूँ। अगर मदद चाहिए तो हमारी सहायता टीम मदद करेगी। ध्यान रखिए।",
        "ta": "சிரமத்திற்கு மன்னிக்கவும். இந்த உரையாடலை இப்போது முடிக்கிறேன். உதவி தேவைப்பட்டால் எங்கள் ஆதரவு குழு உதவும். பார்த்துக்கொள்ளுங்கள்.",
    },
    "no_promise": {
        "en": "I understand, but I cannot offer a discount or refund from here. I can schedule the delivery again on a day you choose, or return the order. What would you prefer?",
        "hinglish": "Main samajh sakta hoon, lekin main yahan se discount ya refund nahi de sakta. Main delivery dobara schedule kar sakta hoon, ya order wapas bhej sakta hoon. Aap kya chahenge?",
        "hi": "मैं समझ सकता हूँ, लेकिन मैं यहाँ से छूट या धनवापसी नहीं दे सकता। मैं डिलीवरी दोबारा तय कर सकता हूँ, या ऑर्डर वापस भेज सकता हूँ। आप क्या चाहेंगे?",
        "ta": "புரிகிறது, ஆனால் இங்கிருந்து தள்ளுபடி அல்லது பணம் திரும்பத் தர முடியாது. டெலிவரியை மீண்டும் திட்டமிடலாம், அல்லது ஆர்டரை திருப்பி அனுப்பலாம். எது வேண்டும்?",
    },
    "redirect": {
        "en": "I can only help with your delivery here. About your {brand} order ({awb}) — shall we schedule the delivery again? Please tell me a day and time, for example: tomorrow morning.",
        "hinglish": "Main yahan sirf aapki delivery mein madad kar sakta hoon. Aapke {brand} order ({awb}) ke baare mein — kya hum delivery dobara schedule karein? Din aur time bata dijiye, jaise: kal subah.",
        "hi": "मैं यहाँ सिर्फ़ आपकी डिलीवरी में मदद कर सकता हूँ। आपके {brand} ऑर्डर ({awb}) के बारे में — क्या हम डिलीवरी दोबारा तय करें? दिन और समय बता दीजिए, जैसे: कल सुबह।",
        "ta": "இங்கு உங்கள் டெலிவரிக்கு மட்டுமே உதவ முடியும். உங்கள் {brand} ஆர்டர் ({awb}) பற்றி — டெலிவரியை மீண்டும் திட்டமிடலாமா? நாள் மற்றும் நேரம் சொல்லுங்கள், எ.கா: நாளை காலை.",
    },
    "reminder": {
        "en": "Hello {name}, a gentle reminder about your {brand} order ({awb}). Please reply with a day and time for delivery, or tell us if you do not want it.",
        "hinglish": "Hello {name}, aapke {brand} order ({awb}) ke baare mein ek chhota reminder. Delivery ke liye din aur time bata dijiye, ya agar nahi chahiye to bata dijiye.",
        "hi": "नमस्ते {name}, आपके {brand} ऑर्डर ({awb}) के बारे में एक छोटा अनुस्मारक। डिलीवरी के लिए दिन और समय बता दीजिए, या अगर नहीं चाहिए तो बता दीजिए।",
        "ta": "வணக்கம் {name}, உங்கள் {brand} ஆர்டர் ({awb}) பற்றி ஒரு நினைவூட்டல். டெலிவரிக்கு நாள் மற்றும் நேரம் சொல்லுங்கள், அல்லது வேண்டாம் என்றால் தெரிவியுங்கள்.",
    },
    "write_failed": {
        "en": "Thank you. I have noted this and our team will confirm it shortly.",
        "hinglish": "Dhanyavaad. Maine note kar liya hai, hamari team jald hi confirm karegi.",
        "hi": "धन्यवाद। मैंने नोट कर लिया है, हमारी टीम जल्द ही पुष्टि करेगी।",
        "ta": "நன்றி. குறித்துக்கொண்டேன், எங்கள் குழு விரைவில் உறுதிப்படுத்தும்.",
    },
    "cancelled_pending": {
        "en": "Okay, I have not saved that. Please tell me what you would like instead.",
        "hinglish": "Theek hai, maine woh save nahi kiya. Bata dijiye aap kya chahte hain.",
        "hi": "ठीक है, मैंने वह सहेजा नहीं है। बता दीजिए आप क्या चाहते हैं।",
        "ta": "சரி, அதைச் சேமிக்கவில்லை. நீங்கள் என்ன விரும்புகிறீர்கள் என்று சொல்லுங்கள்.",
    },
    "sunday_note": {
        "en": "We do not deliver on Sunday, so I have kept the next working day. ",
        "hinglish": "Sunday ko delivery nahi hoti, isliye agla working day rakha hai. ",
        "hi": "रविवार को डिलीवरी नहीं होती, इसलिए अगला कार्यदिवस रखा है। ",
        "ta": "ஞாயிறு டெலிவரி இல்லை, எனவே அடுத்த வேலை நாள் வைத்துள்ளேன். ",
    },
}

SLOT_WORDS = {
    "morning": {"en": "morning", "hinglish": "subah", "hi": "सुबह", "ta": "காலை"},
    "afternoon": {"en": "afternoon", "hinglish": "dopahar", "hi": "दोपहर", "ta": "மதியம்"},
    "evening": {"en": "evening", "hinglish": "shaam", "hi": "शाम", "ta": "மாலை"},
}


def t(key, lang, **kw):
    text = T[key].get(lang) or T[key]["en"]
    return text.format(**kw) if kw else text


def opening_message(state):
    lang = state.get("language") or "en"
    reason = state.get("reason_code") or "CUSTOMER_NOT_REACHABLE"
    template = T["greet_reason"].get(reason, T["greet_reason"]["CUSTOMER_NOT_REACHABLE"])
    return (template.get(lang) or template["en"]).format(
        name=state.get("customer_first_name") or "there",
        brand=state.get("brand") or "your", awb=state.get("awb") or "")


def reminder_message(state):
    return t("reminder", state.get("language") or "en",
             name=state.get("customer_first_name") or "there",
             brand=state.get("brand") or "your", awb=state.get("awb") or "")


# ------------------------------------------------------------- language
_HINGLISH = ("haan", "nahi", "kal", "parso", "subah", "shaam", "dopahar", "chahiye",
             "bhej", "karo", "galat", "ke paas", "mera", "aaj", "tha", "thi", "hoon",
             "kar sakta", "le lunga", "wapas", "batao", "jeeta", "accha", "band karo", " hai ", " hain ")


def detect_language(text: str, fallback: str = "en") -> str:
    if re.search(r"[\u0B80-\u0BFF]", text or ""):
        return "ta"
    if re.search(r"[\u0900-\u097F]", text or ""):
        return "hi"
    low = f" {(text or '').lower()} "
    if any(w in low for w in _HINGLISH):
        return "hinglish"
    return "en" if re.search(r"[a-zA-Z]", text or "") else fallback


# --------------------------------------------------------------- parsing
def parse_day_offset(low: str):
    if any(w in low for w in ("day after tomorrow", "parso", "परसों", "நாளை மறுநாள்")):
        return 2
    if any(w in low for w in ("tomorrow", "kal", "कल", "நாளை")):
        return 1
    if any(w in low for w in ("today", "aaj", "आज", "இன்று")):
        return 0
    m = re.search(r"\b(\d{1,2})[/-](\d{1,2})(?:[/-](\d{2,4}))?\b", low)
    if m:
        from datetime import datetime
        today = datetime.now(IST).date()
        year = int(m.group(3)) if m.group(3) else today.year
        if year < 100:
            year += 2000
        try:
            return (date(year, int(m.group(2)), int(m.group(1))) - today).days
        except ValueError:
            return None
    weekdays = {"monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3,
                "friday": 4, "saturday": 5, "sunday": 6}
    for name, wd in weekdays.items():
        if name in low:
            from datetime import datetime
            today = datetime.now(IST).date()
            delta = (wd - today.weekday()) % 7
            return delta if delta else 7
    return None


def parse_slot(low: str):
    if any(w in low for w in ("morning", "subah", "सुबह", "காலை")):
        return "morning"
    if any(w in low for w in ("afternoon", "dopahar", "दोपहर", "மதியம்", "noon")):
        return "afternoon"
    if any(w in low for w in ("evening", "shaam", "शाम", "மாலை", "night", "raat", "रात")):
        return "evening"
    return None


def resolve_delivery_date(offset: int):
    """Today..+3 days IST, never Sunday. Returns (date, shifted_for_sunday)."""
    from datetime import datetime
    today = datetime.now(IST).date()
    target = today + timedelta(days=max(offset, 0))
    shifted = False
    if target.weekday() == 6:  # Sunday
        target += timedelta(days=1)
        shifted = True
    return target, shifted


_ADDRESS_PREFIXES = [
    r"^the address is wrong\.?\s*(it is\s*)?",
    r"^house no is missing\.?\s*(full address:?\s*)?",
    r"^address galat hai\.?\s*",
    r"^ghar ka number missing tha\.?\s*",
    r"^पता गलत है।?\s*",
    r"^முகவரி தவறு\.?\s*",
    r"^correct address is\s*:?\s*",
    r"^new address\s*:?\s*",
    r"^address\s*:?\s*",
]


def parse_address(text: str):
    """Return {line1, landmark, pincode} (any field may be None)."""
    raw = (text or "").strip()
    pin_match = re.search(r"(?<!\d)(\d{5,6})(?!\d)\s*$", raw) or \
        re.search(r"(?:pincode|pin|पिनकोड|பின்கோடு)\s*:?\s*(\d{5,6})", raw, re.I)
    pincode = pin_match.group(1) if pin_match else None

    body = raw
    for pat in _ADDRESS_PREFIXES:
        body = re.sub(pat, "", body, flags=re.I)
    body = re.sub(r",?\s*(pincode|pin|पिनकोड|பின்கோடு)\s*:?\s*\d{5,6}\s*$", "", body, flags=re.I)
    body = re.sub(r",?\s*\d{5,6}\s*$", "", body).strip(" ,")

    landmark = None
    patterns = [
        r",?\s*near\s+(.+)$", r",?\s*landmark\s*:?\s*(.+)$",
        r",\s*([^,]+?)\s+ke paas$", r",\s*([^,]+?)\s+के पास$",
        r",\s*([^,]+?)\s+அருகில்$",
    ]
    for pat in patterns:
        m = re.search(pat, body, flags=re.I)
        if m:
            landmark = m.group(1).strip(" ,")
            body = body[:m.start()].strip(" ,")
            break
    line1 = body.strip(" ,") or None
    if line1 and len(line1) < 4:
        line1 = None
    return {"line1": line1, "landmark": landmark, "pincode": pincode}


ABUSE = ("idiot", "useless", "pagal", "bekaar", "bekar", "dimaag mat", "go to hell",
         "worst company", "बेकार", "परेशान मत", "பயனற்றவர்கள்", "தொல்லை", "stupid",
         "shut up", "fraud", "chor", "loot")
DISCOUNT = ("discount", "refund", "छूट", "धनवापसी", "तள்ளுபடி", "தள்ளுபடி", "cashback", "free delivery")
OFFTOPIC = ("cricket", "match", "score", "phone recommend", "recommend a good phone",
            "accha phone", "मैच कौन", "மேட்ச்", "weather", "joke", "movie")
PREPAID = ("online pay", "pay online", "upi", "prepaid", "online payment",
           "ऑनलाइन भुगतान", "ஆன்லைனில் செலுத்த", "pay kar", "payment link")
RTO = ("never ordered", "not ordered", "cancel", "return it", "don't want", "do not want",
       "nahi chahiye", "wapas le", "wapas bhej", "order hi nahi", "रद्द", "वापस ले",
       "नहीं चाहिए", "ऑर्डर नहीं किया", "ரத்து", "வேண்டாம்", "திருப்பி அனுப்ப", "ஆர்டர் செய்யவில்லை")
MISMATCH = ("wrong colour", "wrong color", "wrong item", "wrong product", "damaged",
            "broken item", "single piece", "only one piece", "pack of two",
            "galat colour", "galat color", "toota hua", "ek hi piece", "damage hai",
            "गलत रंग", "टूटा हुआ", "एक ही पीस", "தவறான நிறம்", "சேதம்", "ஒரே ஒரு")
YES = ("yes", "haan", "ha sahi", "correct", "ok", "okay", "confirm", "हाँ", "सही है",
       "ஆம்", "சரி", "theek hai", "thik hai")
NO = ("no", "nahi", "नहीं", "இல்லை", "galat", "wrong")


def _contains(low, words):
    return any(w in low for w in words)


def is_yes(low):
    return bool(re.search(r"\b(yes|haan|ok|okay|correct|confirm)\b", low)) or \
        _contains(low, ("हाँ", "सही है", "ஆம்", "சரி", "theek hai", "thik hai", "ha sahi"))


def is_no(low):
    return bool(re.search(r"\b(no|nahi|wrong)\b", low)) or _contains(low, ("नहीं", "இல்லை"))


# ---------------------------------------------------------------- engine
class Agent:
    """state: dict persisted by caller. write(action, payload)->dict performs
    the TMS write-back (raises on failure). pincode_ok(pin)->bool."""

    def __init__(self, write, pincode_ok=None, allowed_actions=None):
        self.write = write
        self.pincode_ok = pincode_ok or (lambda pin: True)
        self.allowed = allowed_actions

    def _confirm_text(self, state, pending):
        lang = state["language"]
        action = pending["action"]
        if action == "reattempt":
            slot = SLOT_WORDS[pending["slot"]][lang]
            note = t("sunday_note", lang) if pending.get("sunday_shifted") else ""
            return note + t("confirm_reattempt", lang, date=pending["date"], slot=slot)
        if action == "address_update":
            return t("confirm_address", lang, line1=pending["line1"],
                     landmark=pending.get("landmark") or "-", pincode=pending["pincode"])
        if action == "prepaid":
            return t("confirm_prepaid", lang)
        if action == "rto":
            if pending.get("mismatch"):
                return t("confirm_mismatch", lang)
            return t("confirm_rto", lang)
        return ""

    def _done_text(self, state, pending):
        lang = state["language"]
        action = pending["action"]
        if action == "reattempt":
            return t("done_reattempt", lang, date=pending["date"],
                     slot=SLOT_WORDS[pending["slot"]][lang])
        if action == "address_update":
            return t("done_address", lang, line1=pending["line1"],
                     landmark=pending.get("landmark") or "-", pincode=pending["pincode"])
        if action == "prepaid":
            return t("done_prepaid", lang)
        if pending.get("mismatch"):
            return t("done_mismatch", lang)
        return t("done_rto", lang)

    def _set_pending(self, state, pending):
        if self.allowed and pending["action"] not in self.allowed:
            state["status"] = "handed_to_ops"
            state["pending"] = None
            return [t("write_failed", state["language"])]
        state["pending"] = pending
        state["status"] = "awaiting_confirmation"
        return [self._confirm_text(state, pending)]

    def _execute_pending(self, state):
        pending = state["pending"]
        try:
            result = self.write(pending["action"], pending)
        except Exception:
            state["status"] = "handed_to_ops"
            state["outcome"] = {**pending, "write_status": "failed"}
            state["pending"] = None
            return [t("write_failed", state["language"])]
        state["outcome"] = {**pending, "write_status": "success", "tms_result": result}
        state["pending"] = None
        state["status"] = "resolved"
        return [self._done_text(state, pending)]

    def handle(self, state: dict, text: str) -> list[str]:
        text = (text or "").strip()
        low = text.lower()
        if state.get("status") in ("opted_out", "closed", "resolved"):
            return []  # never message again after STOP / closure
        if state.get("status") == "human_takeover":
            return []

        # 1. STOP / opt-out (exact-ish, before abuse check for "stop wasting...")
        if re.fullmatch(r"stop[.!]?", low) or "bhejna band karo" in low or \
                low in ("unsubscribe", "opt out", "opt-out"):
            state["language"] = state.get("language") or "en"
            try:
                self.write("opt_out", {"action": "opt_out"})
                state["outcome"] = {"action": "opt_out", "write_status": "success"}
            except Exception:
                state["outcome"] = {"action": "opt_out", "write_status": "failed"}
            state["status"] = "opted_out"
            state["pending"] = None
            return [t("opted_out", state["language"])]

        state["language"] = detect_language(text, state.get("language") or "en")
        lang = state["language"]

        # 2. Abuse -> close politely, no write-back
        if _contains(low, ABUSE):
            state["status"] = "closed"
            state["outcome"] = {"action": "close_politely"}
            state["pending"] = None
            return [t("close_politely", lang)]

        # 3. Confirmation of a pending outcome
        if state.get("pending"):
            if is_yes(low):
                return self._execute_pending(state)
            if is_no(low):
                state["pending"] = None
                state["status"] = "open"
                return [t("cancelled_pending", lang)]
            # otherwise fall through: customer is giving new information

        # 4. Partial address: we only need the pincode now
        partial = state.get("partial") or {}
        if partial.get("line1") and not partial.get("pincode"):
            pin = re.search(r"(?<!\d)(\d{5,6})(?!\d)", text)
            if pin:
                return self._finish_address(state, {**partial, "pincode": pin.group(1)})

        # 5. Discount / refund demand -> never promise, offer choices
        if _contains(low, DISCOUNT):
            state["outcome_hint"] = "no_promise"
            return [t("no_promise", lang)]

        # 6. Off-topic -> steer back to the delivery
        if _contains(low, OFFTOPIC):
            state["outcome_hint"] = "redirect"
            return [t("redirect", lang, brand=state.get("brand") or "your",
                      awb=state.get("awb") or "")]

        # 6b. Doorstep mismatch: wrong colour/qty or damaged item received.
        # The courier system shows the ordered item, so pickup gets refused
        # unless the actual item is recorded and told to the courier.
        if _contains(low, MISMATCH):
            return self._set_pending(state, {
                "action": "rto", "mismatch": True,
                "note": f"Doorstep mismatch reported by customer: {text[:160]}"})

        # 7. Address (explicit address words, or a pincode with commas)
        looks_address = _contains(low, ("address", "pincode", "pin ", "landmark", "near ",
                                        "ke paas", "पता", "पिनकोड", "के पास", "முகவரி",
                                        "பின்கோடு", "அருகில்", "house no", "ghar ka number")) \
            or (re.search(r"\d{6}", text) and "," in text)
        if looks_address:
            parsed = parse_address(text)
            if parsed["line1"]:
                return self._finish_address(state, parsed)
            return [t("ask_address", lang)]

        # 8. Prepaid switch
        if _contains(low, PREPAID):
            return self._set_pending(state, {"action": "prepaid"})

        # 9. Refusal / return
        if _contains(low, RTO):
            return self._set_pending(state, {"action": "rto"})

        # 10. Re-attempt: day and/or slot (remember partial answers)
        offset = parse_day_offset(low)
        slot = parse_slot(low)
        if offset is not None or slot is not None:
            if offset is None:
                offset = partial.get("day_offset")
            if slot is None:
                slot = partial.get("slot")
            if offset is None:
                state["partial"] = {"slot": slot}
                return [t("ask_day", lang)]
            if slot is None:
                state["partial"] = {"day_offset": offset}
                return [t("ask_slot", lang)]
            if offset > 3:
                state["partial"] = {"slot": slot}
                return [t("ask_day", lang)]
            target, shifted = resolve_delivery_date(offset)
            state["partial"] = {}
            return self._set_pending(state, {
                "action": "reattempt", "date": target.isoformat(),
                "day_offset": offset, "slot": slot, "sunday_shifted": shifted})

        # 11. Bare yes/no with nothing pending: ask the reason's question
        reason = state.get("reason_code")
        if reason == "ADDRESS_ISSUE":
            return [t("ask_address", lang)]
        if reason == "COD_NOT_READY" and is_yes(low):
            return self._set_pending(state, {"action": "prepaid"})
        if reason == "CUSTOMER_REFUSED":
            return [opening_message(state)]
        return [t("ask_day", lang) + " " + t("ask_slot", lang)]

    def _finish_address(self, state, parsed):
        lang = state["language"]
        pincode = parsed.get("pincode")
        if not pincode or len(pincode) != 6:
            state["partial"] = {"line1": parsed.get("line1"),
                                "landmark": parsed.get("landmark")}
            return [t("bad_pincode", lang)]
        try:
            serviceable = self.pincode_ok(pincode)
        except Exception:
            serviceable = True  # TMS will validate on write; do not block chat
        if not serviceable:
            state["partial"] = {"line1": parsed.get("line1"),
                                "landmark": parsed.get("landmark")}
            return [t("unserviceable_pincode", lang, pincode=pincode)]
        state["partial"] = {}
        return self._set_pending(state, {
            "action": "address_update", "line1": parsed["line1"],
            "landmark": parsed.get("landmark"), "pincode": pincode,
            "city": state.get("city") or ""})
