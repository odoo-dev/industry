from datetime import datetime, timedelta, timezone
from getpass import getpass
from uuid import uuid4
from pprint import pprint
import json

from zeep import Client
from zeep.wsse.username import UsernameToken
from zeep.wsse.utils import WSU
from zeep.helpers import serialize_object

# We only need to provide the WSDL URL to Zeep. Zeep automatically discovers the endpoint/
# from the WSDL and sends requests to it.

#  WSDL: Tells you how to use the API.
#  Endpoint: The actual address where you send API requests and receive data.

# Zeep reads the WSDL to understand the API structure.
# Zeep sends the actual SOAP request to the endpoint.


# test API:
WSDL = "https://kbopub-acc.economie.fgov.be/kbopubws180000/services/wsKBOPub?wsdl"
# endpoint : https://kbopub-acc.economie.fgov.be/kbopubws180000/services/wsKBOPub


# # production api
# WSDL = "https://kbopub.economie.fgov.be" "/kbopubws180000/services/wsKBOPub?wsdl"
# endpoint : https://kbopub.economie.fgov.be/kbopubws180000/services/wsKBOPub

username = input("Enter a username: ")
password = getpass("Enter a password: ")

now = datetime.now(timezone.utc)

timestamp = WSU.Timestamp()
timestamp.extend(
   [
       WSU.Created(now.strftime("%Y-%m-%dT%H:%M:%SZ")),
       WSU.Expires((now + timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")),
   ]
)

client = Client(
   WSDL,
   wsse=UsernameToken(
       username,
       password,
       use_digest=True,
       timestamp_token=timestamp,
   ),
)

# response = client.service.ReadEnterprise(EnterpriseNumber="0314595348", _soapheaders={"requestContext": {"Id": str(uuid4()), "Language": ["fr"],}},)


# response = client.service.ReadEstablishmentByEnterpriseNumber(
#     EnterpriseNumber="0314595348",
#     TypeOfResult="short",
#     _soapheaders={
#         "requestContext": {
#             "Id": str(uuid4()),
#             "Language": ["fr"],
#         }
#     },
# )


response = client.service.ReadCodeList(
    CodeListId="META_CODE_LIST",
    _soapheaders={
        "requestContext": {
            "Id": str(uuid4()),
            "Language": ["fr"],
        }
    },
)


# Fetch Odoo S.A. company information
# response = client.service.ReadEnterprise(
#    EnterpriseNumber="0452116307",
#    _soapheaders={
#        "requestContext": {
#            "Id": str(uuid4()),
#            "Language": ["fr"],
#        }
#    },
# )

pprint(
   json.dumps(
       serialize_object(response),
       indent=4,
       ensure_ascii=False,
       default=str,
       sort_keys=True,
   )
)

