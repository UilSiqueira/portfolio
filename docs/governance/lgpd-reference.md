# LGPD reference: facts verified in primary sources

**Checked:** 2026-12-06; the Amazon Bedrock facts on 2026-12-10; Google on 2026-12-12;
Anthropic and Claude Platform on AWS on 2026-12-14. Re-verify anything older than 6 months, and anything marked
**to confirm**, before relying on it. Quotes are verbatim. Article numbers refer to Lei
13.709/2018 (LGPD) unless stated.

This is not legal advice. It is the factual base the `lgpd-review` skill works from; the
review's output goes to a lawyer.

## The law (Planalto, compiled text)

| Topic | Article | What it says |
|---|---|---|
| Personal data | 5 I | "informação relacionada a pessoa natural identificada ou identificável" |
| Sensitive data | 5 II | origin, belief, politics, union membership, health or sex life, genetic or biometric data linked to a person |
| Controller / operator | 5 VI, VII | controller: "a quem competem as decisões referentes ao tratamento"; operator: "realiza o tratamento de dados pessoais em nome do controlador" |
| Encarregado | 5 VIII | person appointed by controller and operator "para atuar como canal de comunicação" with data subjects and the ANPD (wording amended in 2026) |
| Principles | 6 | good faith; I finalidade, II adequação, III necessidade, IV livre acesso, V qualidade, VI transparência, VII segurança, VIII prevenção, IX não discriminação, X responsabilização e prestação de contas |
| Legal bases | 7 | I consent; II legal obligation; III public policy; IV research; V contract or preliminary steps at the data subject's request; VI exercise of rights in proceedings; VII protection of life; VIII health care; IX legitimate interest; X credit protection |
| Legitimate interest | 10 § 3 | the ANPD may request an impact report (RIPD) when processing rests on legitimate interest |
| What the data subject must be able to know | 9 | I purpose; II form and duration; III controller identity; IV controller contact; V shared use and its purpose; VI agents' responsibilities; VII the rights in art. 18 |
| End of processing | 15 | purpose reached or data no longer needed; period ended; data subject's request (including consent revocation); ANPD order |
| Keeping data after the end | 16 | only for: I legal obligation; II research (anonymized where possible); III transfer to a third party within the law; IV controller's exclusive use, anonymized |
| Data subject rights | 18 | I confirmation; II access; III correction; IV anonymization, blocking or deletion of unnecessary or unlawful data; V portability; VI deletion of consent-based data; VII information on sharing; VIII information on refusing consent; IX consent revocation. Free of charge (§ 5) |
| Response time | 19 | simplified format "imediatamente" (I); complete declaration within 15 days (II) |
| International transfer | 33 | allowed only in listed cases, e.g. II: when the controller offers and proves guarantees ("cláusulas contratuais específicas", standard clauses, global corporate rules, seals); VIII: "consentimento específico e em destaque para a transferência, com informação prévia sobre o caráter internacional da operação" |
| Records | 37 | "O controlador e o operador devem manter registro das operações de tratamento de dados pessoais que realizarem, especialmente quando baseado no legítimo interesse." |
| Encarregado | 41 | "O controlador deverá indicar encarregado"; § 1: identity and contact "divulgadas publicamente, de forma clara e objetiva, preferencialmente no sítio eletrônico do controlador" |
| Security | 46 | technical and administrative measures against unauthorized access and accidental or unlawful destruction, loss, alteration, disclosure; § 2: from design to execution |
| Incident | 48 | communicate to the ANPD and the data subject an incident "que possa acarretar risco ou dano relevante aos titulares", "em prazo razoável, conforme definido pela autoridade nacional"; minimum content in § 1 I–VI |
| Fine | 52 II | "até 2% (dois por cento) do faturamento ... no Brasil no seu último exercício, excluídos os tributos, limitada, no total, a R$ 50.000.000,00 (cinquenta milhões de reais) por infração" |
| Sanctions in force | 65 I-A | arts. 52–54 since 1 August 2021 |

## ANPD regulations

**Resolução CD/ANPD nº 15/2024, incident communication** (full text read on normasbrasil,
a third-party reproduction; **to confirm** against the DOU):

- Communicate when the incident may cause relevant risk or harm (art. 4). It is relevant
  when it can significantly affect fundamental rights **and** involves at least one of:
  sensitive data; data of children, adolescents or elderly people; financial data;
  authentication data; data under legal, judicial or professional secrecy; large-scale
  data (art. 5).
- Deadline: **3 business days** to the ANPD (art. 6) and to the data subjects (art. 9),
  counted from when the controller knows the incident affected personal data.
- The ANPD notice can be complemented within 20 business days (art. 6 § 3).
- The notice to data subjects is in plain language and individual where possible, with
  the items of art. 9 I–VII, including a contact.
- **Incident register:** every incident, including those not communicated, kept for at
  least **5 years** (art. 10).
- Small-scale agents: the deadlines are doubled (art. 6 § 8, art. 9 § 6).

**Resolução CD/ANPD nº 2/2022, small-scale agents** (full text read on normasbrasil;
**to confirm** against the DOU):

- Small-scale agents include microenterprises, small businesses, startups and natural
  persons (art. 2).
- Excluded when processing is **high risk**: at least one general criterion (large scale,
  or significant effect on fundamental rights) **and** one specific criterion (emerging
  or innovative technology; surveillance of public areas; solely automated decisions;
  sensitive data or data of children, adolescents or elderly people) (arts. 3 and 4).
  Excluded also above the revenue limits.
- Simplified record of processing (art. 9).
- No obligation to appoint an encarregado, but a **channel for data subjects** is
  required (art. 11).
- Doubled deadlines (art. 14), except for incidents that may harm physical or moral
  integrity. A simplified declaration under art. 19 I may take up to 15 days (art. 15).
- The ANPD may require any waived obligation (art. 16).

**Resolução CD/ANPD nº 19/2024, international transfer** (only the ANPD summary page was
read; the legal text is **to confirm**):

- The ANPD standard clauses (Annex II) are adopted **without modification**, within 12
  months of publication (art. 2, sole paragraph). Publication was 23 August 2024, so the
  period ended in August 2025.
- No foreign standard clauses have been recognized as equivalent. EU SCCs therefore do
  not count as the ANPD's.
- Adequacy: the **European Union** was recognized as adequate by Resolução nº 32/2026
  (26 January 2026). No other country is listed. **The United States is not.**

**Resolução CD/ANPD nº 18/2024, encarregado:** not read (**to confirm**). Art. 41 § 1 of
the law already requires publishing the encarregado's identity and contact.

## Providers

**AWS** (pages read 2026-12-06):

- Brazil data privacy page: AWS offers "a Data Processing Agreement that meets the
  requirements of LGPD". The page does not say whether it includes the ANPD standard
  clauses.
- Service Terms § 1.14.1: "These Service Terms incorporate the AWS Data Processing
  Addendum" when AWS services process Customer Data.
- Customer content stays in the Region(s) the customer chooses.

**Amazon Bedrock:**

- Data protection page: model providers "don't have access to Amazon Bedrock logs or to
  customer prompts and completions".
- Cross-Region inference with a **US geographic profile** routes only among US Regions;
  a global profile may route worldwide.
- Whether prompts are retained at rest: answered on 2026-12-10 by the "Data retention"
  and "Abuse detection" pages:
  - retention is a **per-Region mode**, set for the account or per project. An
    unconfigured Region "falls back to each model's default"; in default mode "AWS may
    retain the data for safety and abuse-prevention purposes. The model provider does not
    receive it." No duration is given for default mode.
  - mode `none`: "Zero data retention. No request or response data is written to durable
    storage by AWS". A model that requires retention is then blocked with an error.
  - models named as requiring retention (2026-12-10): Claude Fable 5, 5.1 and 5.2 ("all
    traffic for up to 30 days") and most OpenAI models (classifier-flagged traffic, up to
    30 days). Claude models released before Fable 5 are unchanged. Cohere and embedding
    models are not mentioned.
  - retained data "are not shared with third-party model providers".
- Geographic cross-Region profiles (2026-12-10): requests "stay within that geography";
  "Data is encrypted in transit between AWS Regions" and stays "on the AWS network";
  "To the extent we store data for abuse detection, your input prompts and output results
  will be stored in the destination region". CloudTrail logs each call in the source
  Region with the destination Region.
- Training: "AWS and the third-party model providers will not use any inputs to or
  outputs from Amazon Bedrock to train" any model (Bedrock FAQ).
- Third-party models such as Cohere and Anthropic are billed through **AWS Marketplace**
  under the provider's EULA (2026-12-10):
  - AWS Service Terms § 50.12.1: third-party models are "Third-Party Content"; AWS is the
    invoicing party. § 50.12.5: AWS may share information "that does not include Your
    Content" with the provider. § 50.12 does not mention the DPA or name a processor.
  - Cohere's EULA for Bedrock (updated 2025-07-23): "Cohere will not have access to or
    receive any Customer Data" except support data; no training on it; no DPA clause;
    outputs belong to the customer; Ontario law for non-US customers.
  - Cohere's Usage Policy (2024-11-21): public-facing apps must "disclose to the users
    that they are interacting with an AI system"; "legal advice/decisions" is a
    high-risk domain when the service makes "automated determinations about individuals".

**Anthropic (the Claude API and Claude Platform on AWS)** (pages read 2026-12-14):

- Commercial Terms (effective 2025-06-17):
  - training: "Anthropic may not train models on Customer Content from Services"
    (Customer Content = inputs and outputs);
  - DPA: "Data submitted through the Services will be processed in accordance with the
    Anthropic Data Processing Addendum ("DPA"), which is incorporated into these Terms by
    reference". No separate signature;
  - contracting entity outside the EEA, Switzerland and the UK: Anthropic, PBC; governing
    law "the laws of the State of California"; disputes by arbitration in San Francisco.
- Data Processing Addendum (effective 2025-02-24):
  - "With respect to Customer Personal Data, Customer is the controller and Anthropic is
    Customer's processor";
  - transfer mechanisms: EU SCCs (Modules Two and Three), the UK Addendum and a Swiss
    addendum. **No mention of Brazil, the LGPD or the ANPD clauses**;
  - new subprocessors: "reasonable notice" before access; the customer may object
    "within fifteen (15) days", otherwise it is "deemed to consent";
  - breach notice to the customer "without undue delay, but in any event within 48 hours".
- Retention (privacy center article, 2026-07-01): "For Anthropic API users, we
  automatically delete inputs and outputs on our backend within 30 days of receipt or
  generation", except under a longer-retention feature (e.g. Files API), a ZDR agreement,
  Usage Policy enforcement or law. Content flagged as violating the Usage Policy: inputs and
  outputs "for up to 2 years", classification scores "for up to 7 years". Feedback the
  customer sends: 5 years. "Covered Models" (the Claude Fable 5 family) require 30-day
  retention.
- Zero Data Retention: Anthropic "does not store customer prompts or responses at rest
  after the API response is returned"; per organization, on request to Anthropic's sales
  team (on Claude Platform on AWS: "Contact your Anthropic account representative").
- Subprocessors (trust.anthropic.com/subprocessors, no date shown): cloud infrastructure
  from AWS, Google Cloud and Microsoft Azure, each "Worldwide"; Cloudflare for traffic
  routing. The Trust Center lists Claude Platform on AWS certifications as "In-Process Q2
  2027".
- Usage Policy (effective 2026-12-08; it also binds Claude on Bedrock: Anthropic's terms
  for Bedrock say "Customer and its Users may only use the Services in compliance with
  these Terms, including (a) the Usage Policy"):
  - "High-risk AI Recommendation" in the legal field: advising "an individual on their
    legal rights, obligations, or liability, or on what to do in a specific legal matter",
    or preparing legal documents for them to sign or file;
  - for those, "A qualified person must meaningfully review a High-risk AI
    Recommendation, with the authority to change or modify it" (a person with training
    or experience in the field, licensed where the law requires), and the person
    receiving it "must be clearly told that AI was used to produce it". Scope: "anyone
    who uses our products to make a High-risk AI Recommendation", not only consumer apps;
  - excluded: "General information or educational content, including explaining what a
    law says ... without applying it to the individual's circumstances";
  - "All consumer-facing chatbots or AI agents that communicate directly with external
    users must disclose to users that they are interacting with AI rather than a human",
    at least at the start of each session or in the product interface.
- Commercial Terms audience: "you or the organization, company, or other entity that you
  represent"; "Services under these Terms are not for consumer use". Whether a natural
  person building a demo is "consumer use" is not addressed (**to confirm**).
- Claude Platform on AWS (docs page):
  - "Anthropic operates Claude Platform on AWS"; "Anthropic is the data processor for
    inference inputs and outputs. AWS processes billing and identity metadata under the
    marketplace model";
  - "Claude Platform on AWS follows the same data retention policy as the first-party
    Claude API";
  - setup "accepts Anthropic's Commercial Terms of Service and Usage Policy";
  - "Anthropic uses AWS infrastructure to process your API requests, run model inference,
    and store your workspace content"; "For workspaces created before September 18, 2026,
    00:00 UTC, Anthropic might process requests, store data, and run inference outside
    AWS"; "subservices might change without notice";
  - workspaces are bound to one AWS Region, but the Region "does not pin where model
    inference runs"; `inference_geo` does.
- Data residency (docs page): `inference_geo` `"us"`: "Inference runs only in US-based
  infrastructure", at 1.1x the price; `"global"` (the default): "Inference may run in any
  available geography". Workspace geo (storage at rest) is `"us"`, the only value, and is
  not configurable on Claude Platform on AWS.

**Google, personal (consumer) accounts** (pages read 2026-12-12; the privacy policy partly
through a summary, **to confirm** verbatim):

- Processor terms: the Cloud Data Processing Addendum ("Google is a processor and
  Customer is a controller or processor") is for Google Workspace, Cloud Identity and
  Google Cloud accounts. No processor terms for personal accounts were found.
- Privacy Policy (effective 2026-12-10): a section for Brazil presents Google LLC as the
  controller; data centers "around the world"; data may be processed outside the user's
  country.
- Gmail: "Sent messages are automatically copied to the Gmail/Sent folder if your email
  client uses SMTP" (IMAP settings page). Deleted messages go to Trash and, "After 30
  days", are "permanently deleted".
- Sending limit: the limit error appears above "500 emails sent in a day". App passwords
  need 2-Step Verification; Google calls them "not recommended".

## AI legislation

**PL 2338/2023 (AI framework):**

- Passed by the Senate on 10 December 2024.
- In the Câmara, a special committee (rapporteur designated 20 May 2025) was still
  awaiting the report at the last check.
- Not law. Check its status before each review.

## Sources

- [LGPD, compiled text (Planalto)](https://www.planalto.gov.br/ccivil_03/_ato2015-2018/2018/lei/l13709compilado.htm)
- [Resolução CD/ANPD nº 15/2024 (normasbrasil)](https://www.normasbrasil.com.br/norma/resolucao-15-2024_458235.html)
- [ANPD, international transfer](https://www.gov.br/anpd/pt-br/assuntos/assuntos-internacionais/transferencia-internacional-de-dados)
- [Resolução CD/ANPD nº 19/2024 (DOU)](https://www.in.gov.br/en/web/dou/-/resolucao-cd/anpd-n-19-de-23-de-agosto-de-2024-580095396): not read (the connection dropped)
- [AWS, Brazil data privacy](https://aws.amazon.com/compliance/brazil-data-privacy/)
- [AWS Service Terms](https://aws.amazon.com/service-terms/)
- [Amazon Bedrock, data protection](https://docs.aws.amazon.com/bedrock/latest/userguide/data-protection.html)
- [Amazon Bedrock, cross-Region inference](https://docs.aws.amazon.com/bedrock/latest/userguide/cross-region-inference.html)
- [Amazon Bedrock, geographic cross-Region inference](https://docs.aws.amazon.com/bedrock/latest/userguide/geographic-cross-region-inference.html) (2026-12-10)
- [Amazon Bedrock, data retention](https://docs.aws.amazon.com/bedrock/latest/userguide/data-retention.html) (2026-12-10)
- [Amazon Bedrock, abuse detection](https://docs.aws.amazon.com/bedrock/latest/userguide/abuse-detection.html) (2026-12-10)
- [Amazon Bedrock FAQ](https://aws.amazon.com/bedrock/faqs/) (2026-12-10)
- [Amazon Bedrock third-party model terms](https://aws.amazon.com/legal/bedrock/third-party-models/) (2026-12-10)
- [Cohere Usage Policy](https://docs.cohere.com/docs/usage-policy) (2026-12-10)
- [Google Cloud Data Processing Addendum](https://cloud.google.com/terms/data-processing-addendum) (2026-12-12)
- [Google Privacy Policy](https://policies.google.com/privacy) (2026-12-12)
- [Gmail IMAP settings](https://support.google.com/mail/answer/78892), [Delete messages](https://support.google.com/mail/answer/7401), [Sending limits](https://support.google.com/mail/answer/22839), [App passwords](https://support.google.com/accounts/answer/185833) (2026-12-12)
- [Anthropic Commercial Terms](https://www.anthropic.com/legal/commercial-terms) (2026-12-14)
- [Anthropic Data Processing Addendum](https://www.anthropic.com/legal/data-processing-addendum) (2026-12-14)
- [Anthropic, how long do you store my organization's data](https://privacy.claude.com/en/articles/7996866-how-long-do-you-store-my-organization-s-data) (2026-12-14)
- [Claude API, API and data retention](https://platform.claude.com/docs/en/manage-claude/api-and-data-retention) (2026-12-14)
- [Anthropic subprocessors](https://trust.anthropic.com/subprocessors) (2026-12-14)
- [Anthropic Usage Policy](https://www.anthropic.com/legal/aup) (effective 2026-12-08, read 2026-12-14)
- [Claude Platform on AWS](https://platform.claude.com/docs/en/build-with-claude/claude-platform-on-aws) (2026-12-14)
- [Claude API, data residency](https://platform.claude.com/docs/en/manage-claude/data-residency) (2026-12-14)
- [PL 2338/2023 (Câmara)](https://www.camara.leg.br/proposicoesWeb/fichadetramitacao?idProposicao=2487262)
