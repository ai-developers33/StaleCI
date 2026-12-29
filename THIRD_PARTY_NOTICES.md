# Rights and attribution

Ravi Shanker Thadishetti licenses the original StaleCI software and its documentation under the [MIT License](LICENSE). The author's original data, measurements and analytical tables are available under [Creative Commons Attribution 4.0 International](https://creativecommons.org/licenses/by/4.0/) ([license text](LICENSES/CC-BY-4.0.txt)). When reusing those data, cite the version in [CITATION.cff](CITATION.cff), identify any changes and link to the license.

Third-party material retains its own terms. This includes source snapshots and excerpts, upstream test material and upstream portions of patch contexts. The grants above cover only original contributions. Refer to the source-specific notices before redistributing any subset.

## Source inputs

| Material | Where to find the source identifiers and terms |
| --- | --- |
| [QuixBugs](https://github.com/jkoppel/QuixBugs/tree/4257f44b0ff1181dedaedee6a447e133219fcebf), copyright 2017–2019 James Koppel | [Manifest](data/quix/manifest.json) and [MIT license](data/quix/LICENSE). See also [local runner notices](cloud_runner/THIRD_PARTY_NOTICES.md). |
| First three package histories | [Manifest](oss/manifest.json) and [notices](oss/licenses) |
| Additional historical packages | [Manifest](oss/untouched_manifest.json) and [notices](oss/licenses_untouched) |
| V9 holdout | [Manifest](oss/v9_unseen_manifest.json) and [notices](oss/licenses_v9_unseen) |
| V10 multi-module sample | [Manifest](oss/v10_multimodule_manifest.json) and [notices](oss/licenses_v10_multimodule) |
| Cohort A | [Manifest](oss/v15_holdout_manifest.json) and [notices](oss/licenses_v15_holdout) |
| Cohort B | [Manifest](oss/v18_holdout_manifest.json) and [notices](oss/licenses_v18_holdout) |
| Cohort C | [Manifest](oss/v19_holdout_manifest.json) and [notices](oss/licenses_v19_holdout) |
| Cohort D | [Manifest](oss/v20_cohort_d_manifest.json) and [notices](oss/licenses_v20_cohort_d) |

Source files in the eight object directories retain their original bytes. Each object is named by its Git blob ID. The manifests associate the objects with paths and revisions. Patch candidates and reconstructed test inputs are separate from the archived source material. The upstream projects do not endorse this study.

[Apache License 2.0](LICENSES/Apache-2.0.txt) is included for projects that reference it. The [packaging notice](oss/licenses_v19_holdout/packaging_LICENSE) references two alternatives. A [copy of its BSD terms](LICENSES/packaging-BSD.txt) from the packaging 26.4 distribution is included for reference. Cohort D includes [EbookLib](oss/licenses_v20_cohort_d/ebooklib_LICENSE.txt) and [python-chess](oss/licenses_v20_cohort_d/python-chess_LICENSE.txt) under their supplied terms.
