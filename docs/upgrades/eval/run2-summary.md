| Suite | Run | Passed | Rate | Time |
|---|---|---|---|---|
| create | 100 | 100 | 100.0% | 381 s |
| fill | 117 | 117 | 100.0% | 1436 s |
| edit-styling | 121 | 120 | 99.2% | 207 s |
| edit-structure | 100 | 97 | 97.0% | 248 s |
| fit | 104 | 104 | 100.0% | 44 s |
| chains | 146 | 141 | 96.6% | 205 s |
| in-place | 100 | 100 | 100.0% | 404 s |
| export | 100 | 100 | 100.0% | 123 s |

## edit-styling: failures

- `style-vague-11` 'no colours, keep it black': the change asked for is not there

## edit-structure: failures

- `structure-model-6` 'rewrite the summary to sound more confident': the change is not there (I could not make that change: Summary: the new wording added facts you did not give, so I kept it. Can you say it anothe)
- `structure-model-2-3` 'remove my first job': the change is not there (I could not make that change: remove_entry: which entry? give its title or number. Can you say it another way?)
- `structure-model-3-3` 'remove my first job': the change is not there (I could not make that change: remove_entry: which entry? give its title or number. Can you say it another way?)

## chains: failures

- `chain-0-step-19` 'make the summary shorter': step 19 'make the summary shorter' not there (I could not make that change: Profile: the new wording added facts you did not give, so I kept it. C)
- `chain-1-step-19` 'make the summary shorter': step 19 'make the summary shorter' not there (I could not make that change: Profile: the new wording added facts you did not give, so I kept it. C)
- `chain-2-step-19` 'make the summary shorter': step 19 'make the summary shorter' not there (I could not make that change: Summary: the new wording added facts you did not give, so I kept it. C)
- `chain-3-step-19` 'make the summary shorter': step 19 'make the summary shorter' not there (I could not make that change: Summary: the new wording added facts you did not give, so I kept it. C)
- `chain-4-step-19` 'make the summary shorter': step 19 'make the summary shorter' not there (I could not make that change: Summary: the new wording added facts you did not give, so I kept it. C)
