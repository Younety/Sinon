"""English country names as written by world datasets (GDW...) → ISO 3166-1 alpha-2 code,
the form the site table and the reference sources' coverage use."""

from __future__ import annotations

_TABLE = """Afghanistan AF|Albania AL|Algeria DZ|Andorra AD|Angola AO|Argentina AR|Armenia AM|
Australia AU|Austria AT|Azerbaijan AZ|Bangladesh BD|Belarus BY|Belgium BE|Belize BZ|Benin BJ|
Bhutan BT|Bolivia BO|Bosnia and Herzegovina BA|Botswana BW|Brazil BR|Brunei BN|Bulgaria BG|
Burkina Faso BF|Burundi BI|Cambodia KH|Cameroon CM|Canada CA|Central African Republic CF|
Chad TD|Chile CL|China CN|Colombia CO|Costa Rica CR|Cote d'Ivoire CI|Croatia HR|Cuba CU|
Cyprus CY|Czechia CZ|Czech Republic CZ|Democratic Republic of the Congo CD|Denmark DK|
Dominican Republic DO|Ecuador EC|Egypt EG|El Salvador SV|Eritrea ER|Estonia EE|Eswatini SZ|
Ethiopia ET|Fiji FJ|Finland FI|France FR|French Guiana GF|Gabon GA|Georgia GE|Germany DE|
Ghana GH|Greece GR|Greenland GL|Guatemala GT|Guinea GN|Haiti HT|Honduras HN|Hungary HU|
Iceland IS|India IN|Indonesia ID|Iran IR|Iraq IQ|Ireland IE|Isle of Man IM|Israel IL|Italy IT|
Japan JP|Jordan JO|Kazakhstan KZ|Kenya KE|Kosovo XK|Kyrgyzstan KG|Laos LA|Latvia LV|
Lebanon LB|Lesotho LS|Liberia LR|Libya LY|Lithuania LT|Luxembourg LU|Madagascar MG|Malawi MW|
Malaysia MY|Mali ML|Martinique MQ|Mauritania MR|Mexico MX|Moldova MD|Mongolia MN|
Montenegro ME|Morocco MA|Mozambique MZ|Myanmar MM|Namibia NA|Nepal NP|Netherlands NL|
New Caledonia NC|New Zealand NZ|Nicaragua NI|Niger NE|Nigeria NG|North Korea KP|
North Macedonia MK|Northern Cyprus CY|Norway NO|Oman OM|Pakistan PK|Panama PA|
Papua New Guinea PG|Paraguay PY|Peru PE|Philippines PH|Poland PL|Portugal PT|Puerto Rico PR|
Republic of the Congo CG|Romania RO|Russia RU|Rwanda RW|Saudi Arabia SA|Senegal SN|Serbia RS|
Sierra Leone SL|Singapore SG|Slovakia SK|Slovenia SI|Solomon Islands SB|Somalia SO|
South Africa ZA|South Korea KR|South Sudan SS|Spain ES|Sri Lanka LK|Sudan SD|Suriname SR|
Swaziland SZ|Sweden SE|Switzerland CH|Syria SY|Taiwan TW|Tajikistan TJ|Tanzania TZ|
Thailand TH|Togo TG|Trinidad and Tobago TT|Tunisia TN|Turkey TR|Turkmenistan TM|Uganda UG|
Ukraine UA|United Arab Emirates AE|United Kingdom GB|United States US|Uruguay UY|
Uzbekistan UZ|Venezuela VE|Vietnam VN|Western Sahara EH|Yemen YE|Zambia ZM|Zimbabwe ZW"""

CODES: dict[str, str] = {
    item.rsplit(" ", 1)[0].strip(): item.rsplit(" ", 1)[1]
    for item in _TABLE.replace("\n", "").split("|")}


def iso2(name: str | None) -> str | None:
    """'Spain' → 'ES'; an ISO code is returned as is; unknown names give None."""
    if not name:
        return None
    if len(name) == 2 and name.isalpha():
        return name.upper()
    return CODES.get(name.strip())
