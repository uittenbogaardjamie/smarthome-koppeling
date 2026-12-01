"""Facturen (0.4.23): een kleine factuurmodule die helemaal op het kastje draait.

De gegevens staan in <datamap van de add-on>/facturen/ (database en pdf's per jaar) en gaan nooit naar het portaal.
Alleen de standaardbibliotheek. chat.py laadt dit pakket lui: is er hier iets stuk, dan is alleen Facturen even niet
beschikbaar en werkt de rest van de add-on gewoon. Overgenomen uit de proef in facturen/ (geld, db en mail ongewijzigd
op het wachtwoord na; api.py vervangt de FastAPI-app).
"""
