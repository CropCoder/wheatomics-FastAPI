#!/usr/bin/env python2.7
# -*- coding: utf-8 -*-
"""Legacy gene-detail CGI (retired).

The gene page moved to the GeneHub SPA (/GeneHub/gene.html).  This endpoint
only keeps old ``/cgi-bin/geneDetail.py?search=<gene>`` links working: it
answers with a 302 redirect.  The old HTML body — including the external
"Subcellular localization: croppal" link — has been removed; localization is
now rendered from wheatomics_annotation.protein_subcellular_localization by
the GeneHub page itself.
"""

try:
    import cgitb
    cgitb.enable(display=0, logdir='/var/www/html/genepage/')
except Exception:
    pass

import cgi

form = cgi.FieldStorage()

try:
    geneid = form["search"].value.strip()
except Exception:
    geneid = ""

if not geneid:
    print("Status: 302 Found")
    print("Location: /GeneHub/")
    print("")
    raise SystemExit

try:
    from urllib import quote  # python 2
except ImportError:
    from urllib.parse import quote  # python 3

print("Status: 302 Found")
print("Location: /GeneHub/gene.html?gene=" + quote(geneid, safe=""))
print("")
