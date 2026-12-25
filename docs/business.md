# How YourMoments helps people find their photos

**YourMoments answers a question people ask after an event. “Which of these photos might include me?”** This repository contains the part of YourMoments that compares faces and suggests photos for each person. Another part of the product must decide which suggestions the person may see.

Imagine a race photographer uploads 2,000 photos. A runner could browse the whole collection, or the application could use a picture of the runner to suggest a shorter list. That second experience is what this service enables. The race and gallery are examples. The repository does not establish a particular market, pricing model or customer interface.

## Who benefits?

| Person or team | What they need | How matching helps |
| --- | --- | --- |
| Participant | Find photos of themselves, including group shots | A reference image can uncover photos taken before or after they submit it. |
| Photographer | Help the people in a collection discover their work | One batch can be checked against existing references without manually tagging each person. |
| Product team | Connect a person with relevant photos | The service supplies possible user–photo pairs and a similarity level for each pair. |
| Support team | Explain missing or incorrect suggestions | The outcomes below distinguish an empty result from a processing failure. |

These are intended benefits. The repository contains no measurements of time saved, matching accuracy or sales impact.

## A runner’s journey

1. **Maya submits a reference picture.** YourMoments calls this a *facecam*. The application supplies the picture, Maya’s user ID and a creator ID identifying the source of the upload. A clear picture of Maya alone avoids associating someone else’s face with her account.
2. **The service looks for Maya in existing photos.** It turns each detected face into a set of numbers that represents facial features. It stores those numbers for future comparisons and searches photos already on file. If the photographer has yet to upload, Maya may have no suggestions.
3. **A photographer uploads the finish-line photos.** The service examines each picture, saves a copy with boxes around detected faces and compares each face with stored references. A group photo can produce suggestions for several people.
4. **The service reports possible matches.** For example, it might link Maya to photo 42 at similarity level 7. That level describes facial resemblance. It does not establish Maya’s identity or give her permission to see everyone else in the picture.
5. **The application decides what Maya sees.** It needs to save the suggestions, combine duplicates, enforce access rules and present eligible photos. Those steps are outside this repository.

### What if the uploads happen in a different order?

| First arrival | Later arrival | Where the new suggestions appear |
| --- | --- | --- |
| Maya’s facecam | One photographer photo | In the new photo’s result |
| Maya’s facecam | A photographer’s batch | Under individual photos in the batch result |
| Photographer photos | Maya’s facecam | In Maya’s facecam result |

**The order can change how many photos are found.** Suppose 20 existing photos contain Maya. When she submits a reference with one detected face, the service reports at most five matching photo hits for that face. If Maya submits first, each of the 20 later photos gets its own search and could independently match her. A gallery promising every photo would need to address this difference.

There is no scheduled search here that revisits all old photos. The application needs to collect results from all three paths as they arrive.

## What determines a suggestion?

- **Who supplied each image.** If the two uploads have the same creator ID, the service excludes that pair, even if the pictures are identical. The participant’s user ID identifies who receives the association. The creator ID determines which comparisons are excluded.
- **Which photos are eligible for comparison.** The search has no event or album restriction. Photos from different events can become candidates. A product that promises event-only discovery needs an explicit rule for that.
- **How similar the faces look to the model.** The service drops scores below 0.30 and reports qualifying scores on a scale of 1 to 9. Higher levels indicate greater resemblance. Level 9 does not mean a 90% probability.
- **How many faces are detected.** Each face has its own search, limited to five reported hits. Several hits can point to the same photo or user. A group reference can mistakenly associate several people with one account.

## How to interpret the outcome

| What happened | What it means for the business | Recommended response |
| --- | --- | --- |
| A candidate was found | The system found a similar face. It could be someone else. | Check access before display and give people a way to report incorrect suggestions. |
| A result arrived with no suggestions | There may be no eligible photos yet, no detectable face, a creator exclusion or a search failure. | Avoid telling the person that no photos of them exist. Check processing and reference quality first. |
| A facecam says “processed” | The service can set this flag even when it stored no usable face. | Verify a usable reference exists before promising future discovery. |
| No result arrived | Processing or delivery may have failed, or the input may have been rejected. | Trace the original request and check for partial results before trying again. |
| A batch says “SUCCESS” | The worker finished processing the submitted batch and published a result. | Compare the submitted and returned photo IDs before telling the photographer the collection is complete. |

## Business decisions still open

The following are recommendations for product owners. The repository does not implement these policies.

| Decision | Why it matters |
| --- | --- |
| Should participants search only events they joined? | A face match can reveal attendance at another event. Define who may see a suggestion, a preview and an original. |
| Must a reference contain exactly one face? | Accepting a group picture can make another person’s photos appear under the wrong account. |
| Is the promise a shortlist or every relevant photo? | The current per-face limits make exhaustive discovery unreliable, particularly for late sign-ups. |
| How should people opt in, replace a reference, report a mistake or request deletion? | Images, facial feature records and published suggestions can live in different systems. Assign an owner for each step. |
| What happens after discovery? | Gallery display, notifications, purchases and downloads require other product components. This repository provides no evidence of a particular revenue model. |

## How to measure whether it helps

These proposed measures require downstream reporting or a reviewed test collection. No target values are established here.

| Question | Measure |
| --- | --- |
| Are suggestions relevant? | Correctly matched suggestions divided by all reviewed suggestions. Include a sample of lower-scoring results. |
| How many real photos do people miss? | Unique correct photos suggested divided by all known photos of that person in a labeled collection. Compare both upload orders. |
| How soon can someone find a photo? | Time from when both the reference and an eligible photo are available to the first correct suggestion visible to the participant. Track people who never receive one separately. |
| Did the photographer’s whole upload finish? | Unique submitted photo IDs with a completed result divided by all unique submitted photo IDs. |
| Are access rules working? | Count verified cases where someone could view a photo outside their permitted collection. Review each case independently of match accuracy. |

For implementation details, see the [architecture](../README.md#architecture), [matching rules](contracts.md#matching-rules), [support checks](operations.md#delivery-and-troubleshooting) and [known issues](issues.md).
