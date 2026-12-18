# Deployment and inference costs

Planning snapshot checked against provider pages on 18 December 2026. USD before tax. Eligibility, region, credits and billing rules change. Verify the actual account before provisioning. No services were purchased or deployed.

## Choose a starting size

- **Local development** uses the existing CPU, SQLite and disk. No provider spend is required. Electricity, machine time and model downloads still have a cost.
- **Personal proof of concept** can pair a permitted free static site and a free database with an existing, secured always-on host. Keep the source volume backed up. Set explicit storage and traffic budgets and expect pauses. For private testing, running the entire stack locally avoids public exposure.
- **Small commercial pilot** can start with one Linux VM for the API and worker, one private Postgres project, and static hosting. An illustrative monthly subtotal is **$89** for a $44 8 GB Linux IPv4 bundle, $25 Supabase Pro and one $20 Vercel Pro seat. This excludes snapshots, overage, taxes, DNS, support and paid inference. This sizing is a test candidate. Measure peak RAM, disk and sustained decode time on the target before committing. One host is a single point of failure.

| Service | Published allowance or price | Fit for this repository |
| --- | --- | --- |
| [Vercel](https://vercel.com/pricing) | Hobby for personal noncommercial projects, Pro from $20/month | Static frontend, separate staging and production origins. Keep long jobs on the worker. |
| [Supabase](https://supabase.com/pricing) | Free includes two active projects, 500 MB database, 1 GB file storage, 5 GB egress plus 5 GB cached. Inactive free projects can pause after a week. Pro from $25/month. | Private SQL schema and pgvector with session pooling. [Free upload ceiling](https://supabase.com/docs/guides/storage/uploads/file-limits) is 50 MB per object. Enforce a conservative bucket cap. TUS cannot bypass it. |
| [AWS Lightsail](https://aws.amazon.com/lightsail/pricing/) | Linux with public IPv4, 4 GB $24/month or 8 GB $44/month in example pricing | Simple single-host volumes and two containers. [AWS Free Tier](https://aws.amazon.com/free/) offers eligible new accounts $100 initially and up to $100 earned, for up to six months on the Free Plan. Check service eligibility. |
| [EC2](https://aws.amazon.com/ec2/pricing/on-demand/) and [ECS](https://aws.amazon.com/ecs/pricing/) | Region, uptime, instance or task size, block storage, public IP, transfer, load balancer and networking determine the bill | EC2 offers more host control and maintenance. ECS adds scheduling and rollout support. Independent tasks require a shared filesystem or a change to object-first storage. Price EFS, NAT and logs first. |
| [Render Free](https://render.com/docs/free) | 750 free web instance hours per workspace per month, spin-down after 15 idle minutes, no persistent disk | Useful for an API demonstration only. Paid worker capacity and a solution for shared files would be needed. |
| [Railway](https://docs.railway.com/reference/pricing/plans) | Free plan lists $5/month usage for apps that can sleep. Hobby $5/month, Pro $20/month. Example resource rates $10/GB RAM-month, $20/vCPU-month, $0.15/GB-month volume, $0.05/GB egress | 2 GB average memory, 0.5 average vCPU and 20 GB storage imply about $33/month in metered resources before traffic. Check included usage, volume sharing and active worker rules. |
| [Fly.io](https://docs.fly.io/about/free-plan) | Personal organizations can qualify for a $1 initial allowance without a card for seven days and $5 monthly with a card under the free plan | Treat capacity beyond credits as billable. A volume attached to one Machine cannot substitute for storage shared across separate Machines. |

## Compute and licenses

| Option | Decision |
| --- | --- |
| Existing CPU | Use warmed quantized speech, bounded windows, VAD and shared MiniLM weights. Compare [local measurements](benchmark-results.md) first. [Whisper](https://github.com/openai/whisper) and [converted tiny](https://huggingface.co/Systran/faster-whisper-tiny) list MIT. [Multilingual MiniLM](https://huggingface.co/sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2) lists Apache 2.0. Check each checkpoint, gated diarization model, font and codec separately before redistribution. |
| [Modal](https://modal.com/pricing) | Starter lists $30 monthly credits. A T4 at $0.00015/s is $0.54 per GPU-hour, before CPU, RAM, storage and transfers. A ten-minute invocation would consume $0.09 of GPU time alone. Consider an authenticated [web endpoint](https://modal.com/docs/guide/webhooks) with a [persistent weights volume](https://modal.com/docs/guide/volumes) and a strict account budget only after CPU load tests. The durable queue stays in Postgres. No Modal endpoint is included. |
| [Hugging Face ZeroGPU](https://huggingface.co/docs/hub/spaces-zerogpu) | Shared daily quota and queue, Gradio constraints and account eligibility. PRO lists higher usage and up to ten hosted ZeroGPU Spaces. Suitable for demonstrations where permitted. No assumption of continuous API capacity or durable local state. |
| [Colab](https://research.google.com/colaboratory/faq.html) and [Kaggle](https://www.kaggle.com/docs/efficient-gpu-usage) | Interactive experiments only. Accelerators, session duration and eligibility vary. Kaggle describes weekly usage budgets. Check the account meter before a run. Save references and checkpoints to approved persistent storage. Avoid private lecture uploads without consent. |

Use the pretrained models first. For production GPU workers budget for idle time, cache storage and transfer as well as inference. A compatible CUDA worker can use the existing queue with the same mounts. Remote generation is opt-in and may send lecture content off-host. Verify the endpoint contract, license and data handling before adding credentials.

## Enforce a budget

1. Start with one worker slot and set explicit upload, duration, active-job and per-owner source limits. Keep external API variables empty until spending is approved.
2. A 40 MB source uploaded 20 times by different users consumes roughly 800 MB before derivatives. Staging, mirror duplication, playback and retrieval add storage and egress. Reserve separate space for spooled uploads, old galleries, the model cache and backups. Four hours of 16 kHz mono int16 scratch audio alone uses about 461 MB.
3. Alert on total database and object size, private transfer, oldest job, worker errors, free disk, model minutes and provider charges. Configure account spending controls where available. Alerts alone do not cap usage. Disable new remote requests if the budget is reached.
4. Verify object deletion and backup restoration before enabling a retention policy. A database backup alone cannot restore media.
