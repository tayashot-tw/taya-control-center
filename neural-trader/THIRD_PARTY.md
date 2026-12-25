# Upstream sources

`vendor/stonkfly` contains the unmodified data preparation / checksum verification subset of [nftechie/stonkfly](https://github.com/nftechie/stonkfly), commit `78ef3e05ab0fa086032098558d893667068944a0`, MIT. The copyright notice and full license are in `vendor/stonkfly/LICENSE`.

MaleCNS v1.0 data is downloaded from the URLs and SHA256 checksums in `vendor/stonkfly/neural/sources.lock.json`. Dataset information and original publication are in `vendor/stonkfly/neural/datasets.json`; original dataset terms apply separately from the software MIT license. See [MaleCNS](https://male-cns.janelia.org/download/) for data citation and release terms.

`gpu_fly.py` is a separate experimental GPU LIF implementation. It reuses upstream graph preparation and retinal coordinates, but is NOT an implementation of the audited upstream 0.1 ms kernel, its R8 vision, or its dual-compartment learning rule. Graph preservation does not imply preservation of dynamics, learning, or behavior.
