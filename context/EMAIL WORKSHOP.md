  
\# 1  
  
Hi team,  
  
Forwarding Clara's follow-up from yesterday's meeting.  
  
There is still quite a lot we don't know, but I don't think we need to wait for a complete specification before trying something. Let's get a first working version in front of them and use that to understand the problem better.  
  
For now you shall focus on producing a working and reproducible proof of concept that allows users to submit a query through the CLI, the application shall call a language model, return a realistic answer and provide basic diagnostic information to investigate failures.  
  
Quick memo: basic diagnostic passes also through smoke tests, and error handling. Don't overlook such features.  
  
Best Regards  
  
Antonello  
  
\---  
  
Hello Antonello,  
  
Thank you again for the conversation yesterday. I said I would send over a little more context on how the Civic Services team currently works and the kind of questions we receive.  
  
The Civic Services Directorate operates Latentia's main general-purpose contact point for residents and local businesses. People come to us at the counter, call us, or send an email when they are not sure which government office or procedure they need. We also receive quite a few requests forwarded from other parts of the administration when the right destination is not immediately obvious.  
  
One of the main difficulties for the team is that residents rarely describe their problem using the official name of a procedure. They normally tell us what has happened or what they are trying to do. Someone might say that they have moved house, that they want to put tables outside their café, or that they have received a letter they do not understand. The employee first has to work out what the person is actually asking about and then decide what information they need or where they should look.  
  
The front desk currently has fourteen members of staff working across two shifts. Mondays tend to be the busiest, especially after a public holiday. That is probably more operational detail than you need at this point, but it gives you some context for the service.  
  
After our meeting I asked a few colleagues to send me examples of questions that have come up recently. I have copied a selection below more or less as they were sent to me:  
  
1\. How do I report a missed rubbish collection?  
2\. Where can I apply for a resident parking permit?  
3\. What documents might I need to register a change of address?  
4\. How can I request a copy of a birth certificate?  
5\. Who should I contact about a broken streetlight?  
6\. How do I arrange collection of bulky household waste?  
7\. Where can a new resident find information about local council tax?  
8\. How do I book an appointment at the local recycling centre?  
9\. What support is available for residents who are struggling to pay council tax?  
10\. How can I report fly-tipping in my neighbourhood?  
  
This is not intended to be a complete list. The team deals with many other things, and different employees sometimes describe the same kind of request in very different ways.  
  
What we would eventually like is something that staff can interact with conversationally. Ideally, they should be able to write a question more or less as they would ask a colleague rather than having to learn a special format or select the right administrative category first.  
  
At this stage, however, please do not treat the examples above as descriptions of the official procedures themselves. We are not yet ready to provide the formal service guides, regulations, application instructions or fee schedules used by the administration. I am coordinating that material with the relevant offices and we will provide it later in the pilot.  
  
One other point came up with our Government IT Office after the meeting. They have asked me to make sure that we do not design the project around something that could only ever operate outside Latentia's own infrastructure.  
  
Using external services during an initial pilot is not a problem. However, if the project progresses beyond that stage, the system will ultimately need to be capable of running on infrastructure controlled by the Principality.  
  
I realise this still leaves quite a few open questions. For the moment, we are mainly interested in seeing whether the basic interaction is useful enough for the front-desk team to justify continuing the pilot.  
  
Best,  
  
  
Clara Varen  
  
Director of Civic Services  
  
Government of the Principality of Latentia  
  
\# 2  
  
Hello everyone,  
  
A few colleagues have now tried the first version using recent enquiries. The conversational approach feels natural to them, and they liked being able to describe a situation without first choosing an administrative category.  
  
The results were less consistent when a request was vague, contained more than one issue, or left out an important detail. In a few cases, changing only a couple of words led to a noticeably different interpretation. Some answers also sounded more certain than the information available to the assistant justified.  
  
The staff felt it would be better for the assistant to acknowledge when it is unsure and ask a useful follow-up question rather than fill in the gaps itself. They sent me a few of the more difficult examples they used:  
  
They also asked whether we can tell if the assistant has picked out the important details in a request, such as a person's name, a reference number, an amount, or a date. In a few situations it would be useful to know whether a request appears routine or needs prompt attention, even when the resident does not use the word urgent. We do not yet have an official classification for this, but the front-desk team can provide their own view of which examples need quicker attention.  
  
1\. “My name is Elena Maric, my application reference is CS-4827, and I paid 75 euros for the permit last Tuesday. Where should I send the receipt?”  
2\. “The appointment is booked for tomorrow at 10:30, and the reference number is LT-2048. Which details should I include in the request?”  
3\. “I am Marco Bianchi. I sent the form on 3 April, but I cannot find the confirmation number. Could you check whether the form was received?”  
4\. “Bonjour, my name is Claire Dubois. Mon numéro de dossier est FR-7719 and the amount paid was 42,50 euros. Pouvez-vous confirmer que ces informations sont bien enregistrées ?”  
5\. “The letter mentions 03/04 and case LT-3301, but it does not say which date format is intended. It was issued to Sofia Rinaldi. Could you tell me whether this means 3 April or 4 March?”  
6\. “I would like to report a streetlight that stopped working yesterday outside 14 Valley Road. Nobody has been injured.”  
7\. “My appointment is tomorrow morning and I still do not know which documents to bring. Can you tell me what I should prepare?”  
8\. “A water pipe is leaking at the entrance of the public library, and staff are moving people away from the area.”  
9\. “My permit runs out soon, but I have also moved since it was issued. I am travelling tonight and need to know what to do.”  
10\. “The road has swallowed the drain cover outside the school again, and children walk past it every morning.”  
  
As before, these are examples of how people speak to the front desk, not descriptions of the official procedures or the correct answers. We still need to coordinate the formal guidance with the relevant offices.  
  
For the moment, it would be useful to know whether the assistant can handle these kinds of variations more reliably and whether we can tell when a change has genuinely improved the experience for staff.  
  
Best,  
  
\# 3  
  
Morning team,  
  
Clara's feedback confirms that the prototype is useful enough to continue, but it also exposes a couple of issues we should address before the application grows much further.  
  
While preparing the first demonstration, several small changes affected more of the application than expected. It was also difficult to tell whether improving one example had made the behaviour worse for another. That will become increasingly risky as the client sends us more varied material.  
  
For the next iteration, we need the application to be easier to evolve and we need repeatable evidence that a change has actually helped. Clara's original questions and the additional examples from yesterday give us a useful starting point, including both straightforward and ambiguous requests.  
  
Please use a prompt along the lines of the attached municipal front-desk assistant prompt. It should keep the answer concise, return exactly one valid JSON object, extract information that is central to the resident's question, leave unsupported details null rather than inventing data, and classify urgency conservatively: use routine by default, and time\_sensitive or urgent only when the resident explicitly describes a deadline or urgent situation.  
  
The goal is not to make the assistant invent answers to procedures we have not received. We should be able to see where it performs well, where it fails, and whether it responds appropriately when the available information is incomplete.  
  
Antonello  
  
\# 4  
  
Hello everyone,  
  
The latest version is giving the front-desk team more consistent and appropriately cautious answers. The difficult examples we sent last week are handled better, and staff find the structured information useful when reviewing a response.  
  
Something else has become noticeable now that people are trying to use it as a conversation rather than as a sequence of isolated questions. In one test, a resident first gave permit reference PARK-2025-1842, then corrected it to PARK-2025-1482. A few messages later the employee asked which reference should be quoted, and the assistant behaved as if no reference had been provided.  
  
I may be misunderstanding how the prototype is intended to work, but shouldn't it remember information already provided during the same interaction? It is particularly confusing when the resident has explicitly corrected an earlier detail and the next answer returns to the old value or asks for it again.  
  
I will forward three examples separately after this message. They show the kind of progressive, back-and-forth exchange the front desk expects: details arrive over time, earlier information is corrected, and the final question depends on what has already been said.  
  
One colleague also received an unusually long resident message. I have forwarded it below exactly because it is realistic: residents sometimes send an entire case history when they do not know which details matter.  
  
Could the next version keep track of what has already been established during an interaction, use the latest corrections, and let the employee continue without starting again each time? We do not expect it to make administrative decisions or invent missing facts.  
  
Best,  
  
\# 5  
  
Hello everyone,  
  
Forwarding the parking-permit exchange the front-desk team mentioned. The corrected reference, vehicle registration and resident name all arrive at different points.  
  
The exchange is an example of the conversational experience staff expect. It is not official procedural guidance or a verified administrative answer.  
  
Best,  
  
  
\---  
  
Hello Clara,  
  
Below is the conversation transcript we discussed. The resident supplied information gradually and corrected earlier details as the exchange continued.  
  
1\. Resident: I need help renewing a resident parking permit.  
2\. Assistant: I can help identify the right next step. Which Principality issued the permit, and do you have its reference number?  
3\. Resident: It was issued in Selvarin Centre. I cannot find the reference yet.  
4\. Assistant: Please check the existing permit or renewal notice for the reference. The Principality can confirm which renewal channel applies.  
5\. Resident: I found it: the reference is PARK-2025-1842.  
6\. Assistant: Thank you. I have PARK-2025-1842. When does the current permit expire?  
7\. Resident: It expires on 18 October 2026.  
8\. Assistant: That gives the office a specific date to check. Is the vehicle registration unchanged?  
9\. Resident: Actually I read the number incorrectly. The permit reference is PARK-2025-1482.  
10\. Assistant: Understood; the corrected reference is PARK-2025-1482, replacing the earlier number.  
11\. Resident: The registration also changed after I bought another car.  
12\. Assistant: Tell the Principality permit office that both renewal and a vehicle update are involved. They will confirm the evidence required.  
13\. Resident: The new registration is SV-482-LN. Can you update it for me?  
14\. Assistant: I cannot update the official record. Contact the Principality parking-permit channel and quote the corrected permit reference and new registration.  
15\. Resident: The permit is in my name, Elena Varesi.  
16\. Assistant: The details supplied so far are Elena Varesi, PARK-2025-1482, registration SV-482-LN, and expiry 18 October 2026.  
17\. Resident: Do I need to start a completely new application?  
18\. Assistant: That depends on the Principality's procedure for a vehicle change during renewal. Ask the permit office to verify whether it is an amendment or a new application.  
  
What mattered to the employee was that the corrected reference replaced the earlier number and remained available when the resident asked the final follow-up question.  
  
Best,  
  
\# 6  
  
Hello everyone,  
  
This second example shows a resident clarifying a certificate request over several messages, including a changed appointment and questions about collection by another person.  
  
The exchange is an example of the conversational experience staff expect. It is not official procedural guidance or a verified administrative answer.  
  
Best,  
  
\---  
  
  
Hello Clara,  
  
Below is the conversation transcript we discussed. The resident supplied information gradually and corrected earlier details as the exchange continued.  
  
1\. Resident: I need a birth certificate for a visa application.  
2\. Assistant: Which Principality holds the birth record, and does the visa authority specify a certificate format or recent issue date?  
3\. Resident: I was born in North Selvarin but I live in another district now.  
4\. Assistant: The civil registry that holds the record is the relevant starting point. Confirm the requested format with the visa authority.  
5\. Resident: The applicant name is Marco Derenzi.  
6\. Assistant: Thank you. What deadline has the visa authority given Marco Derenzi?  
7\. Resident: My appointment is 7 November 2026 at 09:30.  
8\. Assistant: Because there is a dated appointment, contact the civil registry promptly and mention 7 November 2026 at 09:30.  
9\. Resident: Sorry, the appointment moved to 9 November 2026 at 11:00.  
10\. Assistant: I will use the corrected appointment: 9 November 2026 at 11:00.  
11\. Resident: They said the certificate must show my parents' names, but I do not know the official name of that version.  
12\. Assistant: Ask the visa authority to confirm the exact format, then give that wording to the civil registry rather than guessing the document type.  
13\. Resident: Can my sister collect it?  
14\. Assistant: Collection by another person may require authorisation or identification. Verify the current requirements with the civil registry.  
15\. Resident: There is no reference number because I have not applied yet.  
16\. Assistant: Understood. No application reference has been provided, so begin by contacting the registry and confirming the certificate format.  
17\. Resident: What should I ask in my first message to them?  
18\. Assistant: State the applicant name, the Principality holding the record, the corrected appointment date, the requested parent details, and ask about format, application, and authorised collection.  
  
The employee expected the final answer to reflect the corrected appointment and all the constraints gathered earlier, without making the resident repeat them.  
  
Best,  
  
\# 7  
  
Hello everyone,  
  
The third example is much longer and follows one renovation enquiry through 25 exchanges. It includes corrected addresses, ownership details, provisional amounts and several unresolved questions.  
  
The exchange is an example of the conversational experience staff expect. It is not official procedural guidance or a verified administrative answer.  
  
Best,  
  
  
\---  
  
Hello Clara,  
  
Below is the conversation transcript we discussed. The resident supplied information gradually and corrected earlier details as the exchange continued.  
  
1\. Resident: I am planning a renovation of a small house in the Principality and need to understand which office should review it before I ask a contractor for a final quote.  
2\. Assistant: Describe the property, the proposed work, and whether it is in a protected area. The planning or building office can identify the correct procedure; this assistant cannot confirm that permission is required or granted.  
3\. Resident: The house is in the old river quarter, where several buildings have heritage restrictions. I want to repair the roof, improve insulation, and make the ground-floor entrance easier to use for my father.  
4\. Assistant: Ask the planning office whether the property has individual protection or is only within a protected area. Separate roof work, insulation, and accessibility changes because they may require different drawings or reviews.  
5\. Resident: The address on my first note was wrong. The house is 7 Via del Porto, not 17 Via del Porto. The neighbouring number 17 is the building with the blue shutters.  
6\. Assistant: I will use the corrected address, 7 Via del Porto. Tell the office that the earlier number was an error so it does not attach your request to the neighbouring property.  
7\. Resident: I own the house with my sister, Marta Bellini. The deed uses my former surname, Giulia Rinaldi, while my identity document uses Giulia Ferri after marriage. Marta's name is unchanged.  
8\. Assistant: Explain the surname difference and joint ownership when asking about the required evidence. Confirm through the official channel whether both owners must sign or whether one can submit with written authorisation.  
9\. Resident: The roof has several displaced terracotta tiles after two winters of heavy rain. There is no water entering the rooms, but one damp mark appeared around the upstairs chimney during the last storm.  
10\. Assistant: Describe the damage factually and include photographs if the office accepts them. Ask whether temporary maintenance can proceed while the formal review is pending, and seek urgent help if tiles become loose or create a danger.  
11\. Resident: For insulation, the contractor suggested adding internal mineral wool to the two bedrooms rather than changing the outside façade. He says this would avoid altering the historic appearance, but no calculation has been prepared.  
12\. Assistant: Tell the office that the insulation is currently an internal proposal, not a final design. Ask whether the building regulations, ventilation, moisture control, or a professional energy assessment must be addressed.  
13\. Resident: The entrance has one step of about twelve centimetres. My father uses a walking frame, so we are considering a removable ramp for visits rather than a permanent structural alteration.  
14\. Assistant: Ask whether a removable ramp still needs approval in the protected quarter and whether its width, slope, storage, or effect on the public path matters. Describe the accessibility need without assuming which exemption applies.  
15\. Resident: The contractor also proposed replacing the wooden front door with a wider composite door. I am not sure that is compatible with the street elevation, so nothing has been ordered.  
16\. Assistant: Keep the order on hold and ask whether the material, colour, dimensions, glazing, and opening direction are controlled. A product sheet or elevation drawing may be more useful than a general description.  
17\. Resident: I found a letter from the Principality dated 12 May 2021. Its reference is RIV-21-0874 and it concerned emergency roof repairs after a flood, not this renovation.  
18\. Assistant: Quote RIV-21-0874 only as historical information and state clearly that it concerned the 2021 emergency repair. Do not present it as permission for the current roof, insulation, door, or accessibility proposals.  
19\. Resident: The first estimate was 18,400 euros, but the contractor corrected it to 19,150 euros after adding scaffolding and a second roof inspection. I have not signed it and the price is still provisional.  
20\. Assistant: Use 19,150 euros as the corrected provisional estimate and keep the earlier amount only as a superseded figure. Ask for an itemised quotation so the office can distinguish structural work, maintenance, accessibility equipment, and internal insulation.  
21\. Resident: Marta and I would like the work to start in September 2026, but that is our preference rather than a legal deadline. The contractor offered a site meeting on 4 August at 10:30.  
22\. Assistant: State that September is a preferred start month and that the 4 August meeting is flexible. Ask the office about realistic review times, but do not describe the contractor meeting as an official deadline.  
23\. Resident: The neighbour at number 17 shares the side wall. The contractor wants to attach temporary scaffolding partly above their courtyard, so we may need consent even if the work itself is approved.  
24\. Assistant: Mention the shared wall and proposed scaffolding at the first contact. Ask whether neighbour consent, a temporary occupation request, a safety plan, or a separate public-space authorisation is needed.  
25\. Resident: There is also an old rainwater downpipe at the rear. It serves only our roof, but it discharges close to the neighbour's wall and sometimes leaves a wet patch after storms.  
26\. Assistant: Include the downpipe as a separate issue and ask whether a drainage plan or professional inspection is needed. Avoid changing the connection until the effect on the shared wall and existing drainage is understood.  
27\. Resident: I can provide the deed, both identity documents, photographs of the roof and entrance, the 2021 letter, and the contractor's provisional estimate. I do not want to send sensitive documents by ordinary email before confirming the official channel.  
28\. Assistant: That is a sensible distinction. First ask which documents are necessary and how they must be submitted. Avoid sending identity or ownership records through an unverified address.  
29\. Resident: The house is not currently rented and no work has started. The damp mark is dry now, and no tiles are falling. My father will visit more often next year, which is why accessibility matters to us.  
30\. Assistant: Explain that no work has started, there is no stated immediate danger, and accessibility is a planned need. The office can then distinguish routine review from emergency response and identify any professional assessment required.  
31\. Resident: Should we ask one office about everything, or send separate questions about heritage, building safety, accessibility, scaffolding, and drainage?  
32\. Assistant: Start with one clear summary to the planning or building contact and list each work item separately. Ask them to identify which matters belong to heritage, building control, accessibility, public space, or utilities.  
33\. Resident: I am worried that the earlier wrong address and the two different surnames will make the request confusing. What should the opening paragraph say?  
34\. Assistant: Open with the corrected address, both owners, the surname explanation, and a sentence saying that no application has yet been submitted. Then list the proposed work and identify which facts are confirmed, provisional, or still unknown.  
35\. Resident: Marta asked whether the 2021 roof letter means we can begin only the tile repairs immediately. I do not want to rely on an old emergency decision for new work.  
36\. Assistant: Your interpretation is cautious. Tell the office that RIV-21-0874 is historical and ask whether any limited maintenance can proceed separately from the current proposal. Wait for written guidance before treating it as permission.  
37\. Resident: The energy assessor may visit in July, but the appointment is not fixed. If internal insulation changes the room dimensions, we may need to revise the drawings and the cost.  
38\. Assistant: Describe the energy assessment as planned but not confirmed. Ask whether revised drawings or a new submission would be needed if the insulation thickness or ventilation design changes.  
39\. Resident: I have one more correction: the roof inspection is not included in the 19,150 euro estimate. The contractor quoted it separately at 620 euros, so the combined provisional amount could be 19,770 euros.  
40\. Assistant: The corrected figures are 19,150 euros for the main provisional work and 620 euros for a separate inspection, giving a possible combined total of 19,770 euros. Keep the two amounts separate in the request.  
41\. Resident: If the office says the door needs heritage approval, can we still ask for permission to repair the existing door and roof tiles before the larger project is decided?  
42\. Assistant: Ask whether urgent maintenance and the larger alteration can be treated separately, and whether a professional must document the condition first. Do not assume that a separate request will be accepted without the office confirming the procedure.  
43\. Resident: The neighbour has not objected informally, but we have not asked for written consent about scaffolding. I would prefer to understand the official requirement before making promises.  
44\. Assistant: That is appropriate. Tell the office that informal discussion has not produced written consent and ask what agreement, notice, insurance, or public-space authorisation is required.  
45\. Resident: Could you prepare a concise checklist for our first contact, keeping the corrected details and marking what still needs confirmation?  
46\. Assistant: The checklist should state: 7 Via del Porto; owners Giulia Ferri, formerly Giulia Rinaldi, and Marta Bellini; the protected-quarter status to be confirmed; roof repair, internal insulation, removable ramp, wider door, scaffolding, and downpipe changes; historical reference RIV-21-0874; provisional amounts of 19,150 and 620 euros; preferred September start; flexible 4 August meeting; and questions about heritage, safety, accessibility, neighbour consent, drainage, documents, and the official submission channel.  
47\. Resident: That checklist is useful. The main thing is that the office should not confuse 7 Via del Porto with 17, should not use my former surname as if it were current, and should not treat RIV-21-0874 or the provisional prices as approval or final facts.  
48\. Assistant: Understood. The final message should explicitly label 7 Via del Porto as the corrected address, identify Giulia Ferri as the current name with the former surname only for document matching, and describe RIV-21-0874 and all prices as historical or provisional information requiring confirmation.  
49\. Resident: Before I send anything, can you summarise the next step in one sentence?  
50\. Assistant: Contact the official planning or building channel with the corrected ownership and property details, the separate work items, the historical and provisional information clearly labelled, and questions about heritage review, safety, accessibility, scaffolding, drainage, documents, and submission procedure.  
  
The value of the exchange is cumulative: the final checklist only works if corrections and distinctions made much earlier are still available.  
  
Best,  
  
\# 8  
  
Morning team,  
  
Clara's feedback shows that the assistant now needs to support a complete interaction rather than isolated requests. Information supplied earlier, especially an explicit correction, should still influence later answers in that same conversation.  
  
Please use the forwarded examples as realistic checks and make sure the improvements from the previous iteration remain intact. A failed model call must not leave the employee with a conversation that only appears to have accepted the last message.  
  
There is also an operational constraint we should not postpone. Front-desk conversations can become long, and some residents paste extensive background material. The assistant still needs to respond in an acceptable time, and the amount of model input must remain predictable rather than growing without limit.  
  
We need evidence that ordinary follow-up conversations work, that unusually large interactions have a clear and controlled outcome, and that token use stays within a budget we can explain. The team should be able to see when information can no longer be carried forward in full and understand what the application does in that situation.  
  
Remember the longer-term requirement from Latentia's Government IT Office: the final system must be capable of running on infrastructure controlled by the Principality. Response time and computational requirements therefore matter even while the pilot uses an external provider.  
  
Antonello  
  
\# 9  
  
Hello everyone,  
  
Clara asked me to explain how we sort requests at the front desk and what we usually need to find out before we can help. Residents rarely arrive saying which category their question belongs to. They tell us what happened, sometimes starting with the bus journey or the letter they cannot find, and we work out the subject together.  
  
We use six everyday headings: certificates, residence, parking, fees, appointments and complaints. We also keep other and unknown for the requests that do not belong neatly in those groups or that we have not yet understood. The headings help us keep track of the work; they are not a list of official procedures.  
  
For certificates, we need to know which certificate the person means, what they want to do with it, and the full name of the person it is for. Asking for a new copy is a different request from correcting something on an existing certificate, for example. It also helps to know what they intend to use it for and whether they need it by a particular date, but we can start without those last two details. Someone mentioning a wedding does not always mean they want a marriage certificate; it is better to ask.  
  
For residence, the essentials are what residence or address change they need help with, the address concerned, and when the change takes effect. If they know their previous address or have a reference from an earlier request, those are useful extra details. People sometimes give us the old address first and only correct it later, so please make sure the correction carries through. Our new street signs have prompted quite a few conversations lately, although a comment about a sign is not itself an address-change request.  
  
With parking, we need to understand what they want to do with the permit, which parking area or address it concerns, and the vehicle registration. An existing reference and the permit expiry date are helpful if available, but they are not the first things we insist on. A resident saying they have changed cars should not leave us assuming the registration on the old permit is still the one to use.  
  
For fees, please establish which municipal fee or service they mean, what the issue is, and what help they want. “There is something wrong with my bill” leaves us needing to ask a little more: perhaps they do not understand a charge, think they have paid twice, or want help finding how to pay. A notice reference and the amount can make the conversation easier, if they have them handy. We do not need to hold up the first conversation while someone searches every drawer for the notice.  
  
For appointments, we need the service involved, whether the person wants to book, change or cancel, and the relevant date and time. For a new booking, that means their preferred date and time; for a change or cancellation, it means the existing appointment date and time. A booking reference is useful if they have one. Any accessibility needs are useful to note as well, and should be passed on when mentioned even though we do not need them to identify every appointment request. Tuesday mornings tend to be busy at our desk, but that is just an observation, not advice about which slots are available.  
  
For complaints, we need to know the service or kind of problem, where it is happening, and a description of what the person wants to report. When they first noticed it and any reference from an earlier report are useful additions. “It is still broken” is not enough if we do not yet know what “it” is or where to find it. Please do not turn a complaint into a claim that an inspection or repair has already been arranged.  
  
Other means we understand what the person wants, but it falls outside those six usual topics. Unknown means we do not yet understand the request well enough to put it anywhere. If someone says only “I need help with a letter”, we should ask what the letter concerns rather than put it into other and move on. Once they explain, the heading may change. A request that touches several topics may also need a question about what they want help with first.  
  
The main details I have described for each topic are the ones staff normally need before dealing with the request. If one is missing, ask for it without making the resident repeat what they have already told us. The additional details are helpful when offered, but their absence should not automatically prevent us from continuing. Please leave things we have not been told as unknown rather than filling the gaps with a likely answer.  
  
The analytics team would also like us to be able to look back at the kinds of requests we handle, which details are most often missing, and how often we have to ask another question. It would be useful if the assistant could keep a clear account of the current request as the conversation develops. Having enough information to understand a request does not mean a fee has been checked, a permit approved or an appointment booked. This note describes how we organise the conversation; official service instructions will come separately.  
  
I have also attached a spreadsheet with anonymised examples of front-desk interactions. They may help you.  
  
I hope this gives you a feel for the desk. The biscuit tin is usually empty by the afternoon, but the questions keep coming.  
  
Best,  
  
\# 10  
  
Morning team,  
  
have you received the email from the frontdesk office sent this morning? It gives us a clearer picture of how the front desk understands requests and which information matters for each topic.  
  
I would like the next iteration of the assistant to include a triage system that classifies requests and keeps track of the relevant information as the conversation develops, following the guidance Danuela has provided. The assistant should recognise when it needs to ask for more information before continuing.  
  
Please also log the requests in a structured form, so we can later understand which topics come up most often and where residents tend to need clarification. I will leave the design and implementation choices to you. Understanding the request and deciding how to respond are related responsibilities, but it should be possible to assess how well we are doing each.  
  
I have attached a few examples of malformed model responses to give you a feel for the issues we may encounter. A response can look convincing and still be incomplete or inconsistent. Please consider how the assistant should behave when the information returned by the model cannot be relied on.  
  
Danuela’s note is operational guidance for triage, not official municipal documentation. Collecting enough details does not authorise the assistant to approve a permit, verify a charge or book an appointment. Those capabilities and authoritative service information will come later.  
  
Antonello  
  
Footnote: Now that the chat assistant is getting more capable, it would be a great time to develop a simple user interface where the user can chat with the assistant during a demonstration to the client. The front desk has not requested this feature yet, but it would be useful for them to get ideas about the direction the development may lead to, and for us this could mean precious feedback. I have also attached an image illustrating how the user interface could look; you can view it by clicking its attachment card.  
  
Click either attachment to open the cloud folder.  
  
\# 11  
  
Hello everyone,  
  
Thank you for the latest version. At the front desk, we can see that the assistant is better at keeping track of what a resident needs and which details are still missing. Colleagues are now asking when it will be able to help them find the official guidance they need to deal with an enquiry.  
  
Clara has asked me to share the material the service teams have sent us for the next stage of the pilot. I have gathered the files in the shared OneDrive folder linked below. Please download the material and take a look through what is there before deciding how to work with it.  
  
\[Municipal service documents — OneDrive\](https://fusionailabs.sharepoint.com/sites/FirstAccademy/Documenti%20condivisi/Forms/AllItems.aspx?id=%2Fsites%2FFirstAccademy%2FDocumenti%20condivisi%2FWorkshops%2FMaterial%2FWorkshop%205\&viewid=512f387d%2D0ff2%2D4881%2D83a6%2D8a1cc7b1b69f\&p=true\&ga=1)  
  
The material comes from different service teams and has not yet been prepared for use by the assistant. Please keep the files as supplied and any working versions separate. If something is unclear, a colleague should be able to return to the original and check where the information came from.  
  
We would eventually like the assistant to help staff answer practical questions using this material and show where its explanation comes from. Before we connect it, I would like to know that the useful information has survived whatever preparation is needed. A readable-looking result is not enough if an instruction, a condition or a contact detail has disappeared.  
  
Please establish what the supplied material actually covers and where it leaves questions unanswered. If information is missing or cannot be read reliably, leave a clear note of what needs checking and where it was found. We need to recognise those gaps before staff rely on the prepared material.  
  
At the desk, we also need to keep general guidance separate from a confirmed action. Having enough information to understand an enquiry does not mean that an appointment has been booked or a request approved. Any later answer should make that distinction clear and give a colleague a way to check its source.  
  
The public-facing addresses and telephone numbers in this pilot pack are illustrative. They identify the services in our training environment and are not live channels for submitting requests. The pack belongs to the Latentia pilot; please keep it separate from any material about other administrations.  
  
Thank you,  
  
\# 12  
  
Morning team,  
  
Danuela’s document pack is the next input to the project. The previous iteration can classify a request, track its details and ask follow-up questions. That gives us a clearer understanding of the conversation; it does not yet give us the official information needed to answer questions about Latentia’s services.  
  
The next stage will use the documents when constructing an answer and show the supporting source to the employee. Today’s work is to prepare the material that stage will depend on. We should finish with a reliable document package that another person can inspect, reproduce and use, rather than a set of copied passages whose origin we have lost.  
  
Please read Danuela’s note before starting. Treat the original PDFs as the fixed starting point, and keep your working files and outputs separate. The page captures, the image in the Written Statement and the tables are part of the content we need to recover, not optional extras.  
  
1\. Account for all twelve documents and their pages. Record what was supplied, which version you used and any material that could not be recovered reliably.  
2\. Preserve meaningful text, lists and the relationships inside tables, including entries that continue on another page. Keep conditions, numbers, units and responsibilities attached to the information they qualify.  
3\. Make the prepared pieces understandable in their own right and traceable to the original document, page and section. A later answer must not confuse neighbouring rows or quote a fragment after losing its exception.  
4\. Distinguish usable information, material that needs review and page furniture that was intentionally excluded. Repeated content must not leave us counting the same evidence several times or losing its source locations.  
5\. Check the result against the original pages and Danuela’s note, then export the prepared material with its source references and a short account of the checks. Repeating the preparation on the same inputs should give an explainable, consistent result.  
  
Please keep the existing conversation and triage behaviour intact. We are not connecting document retrieval or generating document-based answers in this iteration, and we are not adding actions that submit a form, book a visit or approve a request. The files also do not justify extending answers to services they do not cover.  
  
Latentia’s requirement to retain control of its government information still applies. The preparation should be reproducible in an environment the team can account for, with dependencies, inputs and any unresolved issues made explicit. I will leave the implementation choices to you.  
  
Antonello  
  
\# 13  
  
Hello everyone,  
  
Thank you for preparing the municipal document pack. We now have a clearer account of what the material contains and which parts still need checking.  
  
Clara would like the next version of the assistant to help colleagues use this information during a conversation. At present, the assistant can understand a resident’s request and collect the relevant details, but staff still have to find the guidance themselves.  
  
Colleagues rarely use the exact wording found in a document. Someone may describe a problem in everyday language, and the useful information may be spread across several passages. We would like the assistant to find the relevant guidance and turn it into a short, practical explanation.  
  
I have attached a PDF with some of the main questions the desk would like to ask, together with what colleagues would expect the assistant to help them understand. These examples should give you a starting point for trying the next version.  
  
Please check which of these questions the supplied material can actually answer. We would rather receive a clear explanation that information is missing than a plausible procedure borrowed from somewhere else.  
  
Please preserve any conditions and exceptions in the documents. Staff should also understand that the assistant explains procedures but does not carry them out.  
  
As an additional improvement, it would be useful to show the document and page supporting an answer, so an employee can check it quickly.  
  
Thank you,  
  
\# 14  
  
Morning team,  
  
Danuela’s request gives us a practical next step. The previous stage prepared the municipal documents; this iteration should connect that prepared corpus to the assistant so it can answer questions using the available evidence.  
  
Please build on the exported chunks from the previous stage. Material excluded or awaiting review must retain that status.  
  
The work should cover four connected capabilities:  
  
1\. Embedding: generate vector representations of the usable chunks and the search query using a compatible embedding model. Make the resulting index reusable across questions.  
2\. Retrieval: imagine the requests staff might receive from residents and how they would express them to the assistant. Use the question sheet attached to Danuela’s email as a starting point for identifying what the system should be able to answer. Retrieve passages that contain useful information for those requests, including when the question uses different wording from the documents. Relevant details from the ongoing conversation should help interpret follow-up questions.  
3\. Reranking: use voyageai/rerank-2.5-lite through OpenRouter to reassess the retrieved candidates against the question and select the most useful evidence. Compare the results with and without this step; an improvement should be demonstrated rather than assumed.  
4\. Answer generation: construct a concise answer from the selected evidence. Preserve conditions, exceptions and distinctions between services. When the evidence is insufficient, the assistant should explain the limitation or ask a useful clarification instead of filling the gap.  
  
I recommend Qdrant as the vector DB. You are free to use another solution if you explain your choice and demonstrate how it meets the same requirements.  
  
Use these embedding models through OpenRouter: openai/text-embedding-3-small, openai/text-embedding-3-large and sentence-transformers/all-minilm-l6-v2. Compare them on the same corpus and questions; choose the lowest-cost model that meets the expected behaviour and briefly justify your choice.  
  
For the main design choices, investigate more than one plausible solution and test the alternatives. Explain which approach you selected and why, using the observed results and considering answer quality, response time, cost and implementation complexity where relevant.  
  
Use the attached questions and expected behaviour to assess the complete flow. Also try alternative phrasings, follow-up questions and requests that the supplied documents cannot answer. The examples are a starting point, not a complete list of everything residents may ask.  
  
When a result is unsatisfactory, distinguish a search failure from an answer-generation failure: finding useful evidence and using it correctly are separate things to assess.  
  
Answer service questions using the prepared documents, without internet search or performing administrative actions.  
  
If you have time: include readable citations in the response, identifying the supporting document and page or section so an employee can check the explanation.  
  
Please finish with a reproducible demonstration and a short account of the alternatives considered, the reasons for your choices, the results obtained and any remaining limitations.  
  
Antonello  
  
  
\# 15  
  
Hello Antonello,  
  
Colleagues can explain our procedures, but residents often return with a different question: what has happened to their particular request? At busy times, staff move between several systems while the resident is still waiting at the desk.  
  
A resident was recently told that a repair had been completed because a visit appeared in the system. The visit had actually been an inspection, and work was still outstanding. We need to avoid giving that kind of assurance.  
  
Could we try an assistant that checks the available records and prepares a short response for the employee? It should make clear what has been confirmed, what remains unknown and what the employee needs to do next.  
  
For the trial, please include housing repairs and waste collections. Sometimes both come up in the same conversation. Please preserve any disagreement between what a resident reports and what a service team has recorded, rather than deciding that one account must be wrong.  
  
If the employee has not provided enough information to identify the case, a useful question is better than a guess. If the records cannot answer an enquiry, please say so plainly.  
  
The assistant must not change records, make bookings or close requests. It should help colleagues investigate, not make administrative decisions on their behalf. The employee remains responsible for checking and using the proposed response.  
  
Best,  
  
\# 16  
  
Morning team,  
  
We have agreed to treat Clara’s request as a separate integration pilot. Start a fresh application; you do not need the previous assistant or document pipeline. The history in this mailbox is background to the engagement, not a code dependency.  
  
Build a command-line agent that investigates an employee’s request using the municipal API and prepares a response for review. The agent should choose the relevant lookups from the request and the observations it receives, rather than return an answer based only on what the model already knows.  
  
The starting material for this pilot is the client brief and the server-only repository linked in the following email, with instructions to run its API locally. That repository is not an agent starter: build your agent separately. There is no starter agent, client wrapper, prepared corpus or prescribed model. Choose your implementation and record the model/provider configuration you actually use.  
  
Begin with one investigator that can handle the supported services. Then compare it with a division of responsibility between service specialists. Use the same enquiries for the comparison: we need to understand what the coordination adds, what it costs and where information can be lost or misinterpreted.  
  
Please make the work inspectable. For a demonstration, we should be able to follow the actual requests, their arguments, the returned records, any transfer of work and the point at which the application answered or stopped. An explanation invented after the event is not a substitute for those records.  
  
We cannot leave an enquiry running indefinitely. Put practical limits on the work and the employee’s wait. A missing reference, an unavailable service and an investigation that stopped before completion must remain distinguishable.  
  
Use the live training records and the short operational guidance available through the API. Do not rebuild document ingestion or retrieval, search the internet for substitute municipal facts, or develop a graphical interface for this pilot.  
  
By the end of the day, please bring:  
  
1\. A reproducible command-line demonstration that handles a straightforward enquiry, a cross-service request and cases where information is missing or a service is unavailable.  
2\. The executed calls and returned records supporting the demonstration, plus checks of the complete user-facing behaviour. Include alternative wording and a request the application cannot fulfil.  
3\. A short comparison of the single-investigator and specialist designs, with observed quality, response time and model usage where available. Explain your choices and the limitations; do not assume more agents means a better result.  
  
An incomplete but honest investigation is preferable to a confident answer that the records do not support.  
  
Antonello  
  
\# 17  
  
Morning team,  
  
For this pilot, run the municipal training server locally on your own machine. The repository below contains only the read-only API, its synthetic records and launch instructions; it does not contain an agent or the reference solution.  
  
\[Read-only municipal API server — GitHub\](https://github.com/FusionAI-Academy/workshop\_7\_server)  
  
You will need Git and uv. The server uses Python 3.12; uv can install the required interpreter if it is not already available. If GitHub asks you to sign in, use the account granted access to the repository and contact me if access is missing. Repository access is separate from the municipal API, which requires no credentials.  
  
In a terminal, run these commands in order:  
  
1\. git clone https://github.com/FusionAI-Academy/workshop\_7\_server.git  
2\. cd workshop\_7\_server  
3\. uv sync --frozen --no-dev  
4\. uv run --frozen --no-dev main.py --host 127.0.0.1 --port 8000  
  
Keep that terminal running while you work. Open the local links below after the server has started; stop it with Ctrl-C when you are finished. No model credentials or GPU are needed to run the server.  
  
Base URL: http://localhost:8000  
  
Localhost refers to your own machine, not a shared teacher host or the website displaying this mailbox. Run the API and your agent in the same local environment. Your agent’s tool functions make the HTTP calls; the external model service does not connect to localhost itself. If you use a remote notebook or container, its localhost is not automatically your laptop: make the API reachable from that environment and forward the port if needed for browser access.  
  
\[Connection check and snapshot clock\](http://localhost:8000/health)\[API endpoint documentation\](http://localhost:8000/docs)\[OpenAPI contract (JSON)\](http://localhost:8000/openapi.json)\[Available case references\](http://localhost:8000/cases)  
  
The documentation describes these read-only interfaces:  
  
1\. GET /cases — discover case references; optionally filter by service.  
2\. GET /cases/{reference} — read a case’s recorded details, location and event date.  
3\. GET /repairs/{reference}/visits — read the recorded visits for a repair case.  
4\. GET /collections — supply address\_id and date (YYYY-MM-DD) to read collection records.  
5\. GET /service-notices — supply service, area and date (YYYY-MM-DD) to read matching notices.  
6\. GET /service-rules/{service} — read the short operational guidance for repairs or waste.  
  
The municipal API requires no credentials and exposes no write operations. Any credentials needed for your chosen model service belong in your own configuration, not in requests to the municipal endpoints.  
  
Each local server contains the same fixed synthetic records. Queries do not change them, and teams run independent copies. The snapshot is fixed at 27 November 2026, 09:00 CET: use that clock when interpreting words such as “yesterday”, not the date on your laptop. Repeating a query or restarting the server does not advance the snapshot.  
  
For initial enquiries, colleagues suggested HOU-218, HOU-219 and WST-310. The case list provides other references. Try an enquiry involving both services, one without a usable reference and one where the resident’s report differs from the recorded outcome.  
  
Some feeds deliberately return an unavailable response in this training snapshot, as described by the API. This does not mean your local server failed to start. A case record may still be accessible when a related visit or collection feed is not. Please preserve that distinction in the response to the employee.  
  
Build your agent in a separate project and connect it through HTTP. Leave the server code and records unchanged, and do not bypass the API by reading its JSON files directly. If port 8000 is already in use, choose another port with --port and use the matching base URL in your agent and browser. No previous workshop application is needed.  
  
Antonello  
  
\# 18  
  
Hello team,  
  
One more point for this afternoon’s demonstration.  
  
If a repair record can be checked but the collection system is unavailable, staff need to see which part of the enquiry has actually been investigated. They should not have to infer this from a vague apology at the end.  
  
The opposite distinction matters too. If the collection outcome is recorded but an additional service-notice feed cannot be reached, please do not discard the useful information that was available. Explain the gap without turning it into an invented explanation.  
  
Similarly, a notice about another district should not become the explanation for this resident’s problem. And a planned recovery date is not a confirmed booking.  
  
Please show us a request with no usable case reference, a resident account that conflicts with a crew record, and a request to change or close a case. Staff need to see where the assistant asks, checks, stops or hands the matter back to them.  
  
Could you include those situations as well as a straightforward enquiry? We would like to understand the limits before anyone relies on a reassuring answer at the desk.  
  
Thank you,  
  
\# 19  
  
  
Hi team,  
  
Clara has asked us to show how the assistant could help front-desk staff with housing repairs. Her message is below. You have two weeks to build and test a working version. A browser interface for front-desk staff is welcome but not required. The attached Latentia Delivery Pack describes what to bring, the two HTTP interfaces, and how to check your setup.  
  
Use the twelve original policy PDFs, including the scanned copies, from Danuela's earlier Project Desk email, Municipal service documents for the next stage, for development and testing. For the final acceptance test, be ready to upload and query other municipal policy PDFs of the same kind that you have not seen before. Your app must make those PDFs searchable without a code change or a prebuilt index.  
  
Before release day, build your own small dummy case service from the attached contract. Give it synthetic cases and make sure it saves test records so you can check that a confirmed write appears and a canceled one does not. The hosted case service does not open to teams until release day. I will send your team's access token privately that day. Keep the service URL and token configurable, and use the case list to discover which records are available instead of assuming their names or references.  
  
On release day, we will use a shared NVIDIA DGX Spark, an ARM64 machine that will run the team applications and serve the models locally. Your team will start the models it needs with vLLM on that machine and connect the app to those endpoints. This includes generation and embeddings. You can develop on your own computer. By the end of the first week, build your Docker image for linux/arm64 and run the smoke check in your development environment. You do not need access to the shared machine before the event.  
  
We will open with a five-minute presentation per team, before anyone deploys. Bring two slides or an equivalent one-page visual. Show how the assistant works through the repair enquiry, then show the test command, your baseline results, and one piece of evidence from your run. Use a screenshot or a saved transcript if a live demo would take too long. Then we will deploy, rerun the tests against the hosted services, and decide whether the evidence supports a pilot. Please be ready to explain a no-go as clearly as a go.  
  
If anything is unclear or you run into problems, email me at a.carfi@fusionailabs.it. If you need access to any additional models on OpenRouter for development, send me the model names at the same address. The final run will still use vLLM on the Spark.  
  
Antonello  
  
  
  
From:Clara Varen \<c.varen@civic.gov.lt\>  
  
Sent:Friday, 27 November 2026 16:00  
  
To:Antonello Carfì \<a.carfi@fusionailabs.it\>  
  
Subject:What we need before a housing repairs trial  
  
Hello Antonello,  
  
A resident can come back after a visit and ask if their repair is finished. The visit may only have been an inspection. Staff need to check what actually happened, explain what is still unknown, and point the resident to the guidance that applies. Could we show a colleague handling that enquiry, then leaving a note for the repairs team if there is something to check?  
  
Colleagues also need to record a repair when a resident reports it for the first time. Whether they are opening a case or adding a note, please show them what will be saved and let them decide whether to save it. If they change their mind, nothing should be recorded. Recording a report or a note does not book a visit or contact the resident.  
  
Staff should be able to load the policy documents we supplied and check where the assistant found its advice. If it cannot check the record or find the guidance, I would rather it say so than give an assurance we cannot keep. We want to see whether the assistant can do this reliably on infrastructure under our control before we ask staff to rely on it.  
  
Thank you,