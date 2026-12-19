# Troubleshooting

Start with `survivalai status` and the install log: `survivalai logs install`.

## The installer stopped

Fix the error it printed and run it again: `sudo survivalai install`. Finished steps are skipped and downloads and the database build resume. To repeat one step: `sudo survivalai install --redo <step>` (list them with `--list-steps`). To change your answers: `--reconfigure`.

## A download or source can't be found

Model repos and ZIM names change. The error names the source. Edit `manifest/models.yaml` or `manifest/packs.yaml`, then `sudo survivalai install --redo download`. Please open an issue so the manifest gets fixed for everyone.

## .local names don't resolve

- Check the service: `systemctl status survivalai-mdns`.
- Android before 12 and some older Linux setups lack mDNS. Use the IP address for the dashboard, or add hosts-file entries for the four names.
- Some routers block multicast between Wi-Fi and wired clients ("AP isolation" or "multicast enhancement").

## Answers don't cite the library

1. In the chat, pick Survival Assistant or Survival Medic (not the plain model).
2. Workspace, Models, Survival Assistant: Survival Core and Survival Reference must be attached and Function Calling set to Legacy. In Default (native) mode Open WebUI does not search attached knowledge on its own.
3. Check the database finished: `survivalai progress`.
4. Run `survivalai test`, then `survivalai eval` to see how many test questions find a matching passage.

## Answers miss things the library covers

Run `survivalai eval`. If retrieval scores are low:

- `survivalai logs reranker` and `survivalai logs embed`: both must be running.
- Admin Panel, Settings, Documents: Hybrid Search on, reranking engine External with `http://reranker:8082/v1/rerank`. `sudo survivalai update` re-applies the settings.
- Ask with the words the manual would use: "bleeding" rather than "blood everywhere".

## The chat model doesn't load or is very slow

- `survivalai logs llama`. "out of memory" means the GPU can't hold the expert layers chosen: raise `MODEL_N_CPU_MOE` in `/etc/survivalai/config.env` by 2 to 4, then `sudo survivalai render && sudo survivalai restart`.
- Speed depends mostly on system RAM bandwidth when experts are offloaded. On Intel B460 boards with i5 CPUs, memory runs at 2666 MT/s regardless of the RAM's rating.

## The database build stalled

The dashboard marks it "stalled?" after 15 minutes without progress. Check `survivalai logs open-webui` and `survivalai logs embed-gpu`, then `sudo survivalai rebuild-db` to resume.

"Building search indexes" at the end can take a while on a big library (the vector index for Everything is several GB). If it was interrupted, searches still work, just slower; `sudo survivalai rebuild-db` builds the indexes again. `survivalai logs postgres` shows database errors.

## Start over

`sudo survivalai uninstall` and keep the downloads when asked, then run the install command again.
