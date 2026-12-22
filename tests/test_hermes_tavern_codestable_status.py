import re
import subprocess
from datetime import date
from pathlib import Path

import yaml


REPO_ROOT = Path(__file__).resolve().parents[1]
ATTENTION_DOC = REPO_ROOT / "design" / "codestable" / "attention.md"
LIFECYCLE_CHECKLISTS = {
    511: REPO_ROOT / "design/codestable/features/2026-07-23-hermes-tavern-phase511-attention-status-sync-through-phase510/2026-07-23-hermes-tavern-phase511-attention-status-sync-through-phase510-checklist.yaml",
    512: REPO_ROOT / "design/codestable/features/2026-07-23-hermes-tavern-phase512-attention-status-sync-through-phase511/2026-07-23-hermes-tavern-phase512-attention-status-sync-through-phase511-checklist.yaml",
    513: REPO_ROOT / "design/codestable/features/2026-07-23-hermes-tavern-phase513-attention-status-sync-through-phase512/2026-07-23-hermes-tavern-phase513-attention-status-sync-through-phase512-checklist.yaml",
}
PHASE_514_CHECKLIST = REPO_ROOT / "design/codestable/features/2026-07-24-hermes-tavern-phase514-attention-status-sync-through-phase513/2026-07-24-hermes-tavern-phase514-attention-status-sync-through-phase513-checklist.yaml"
PHASE_515_CHECKLIST = REPO_ROOT / "design/codestable/features/2026-07-24-hermes-tavern-phase515-attention-status-sync-through-phase514/2026-07-24-hermes-tavern-phase515-attention-status-sync-through-phase514-checklist.yaml"
PHASE_516_CHECKLIST = REPO_ROOT / "design/codestable/features/2026-07-24-hermes-tavern-phase516-attention-status-sync-through-phase515/2026-07-24-hermes-tavern-phase516-attention-status-sync-through-phase515-checklist.yaml"
PHASE_517_CHECKLIST = REPO_ROOT / "design/codestable/features/2026-07-24-hermes-tavern-phase517-attention-status-sync-through-phase516/2026-07-24-hermes-tavern-phase517-attention-status-sync-through-phase516-checklist.yaml"
PHASE_518_DIR = REPO_ROOT / "design/codestable/features/2026-07-24-hermes-tavern-phase518-phase517-lifecycle-coverage-parity"
PHASE_518_DESIGN = PHASE_518_DIR / "2026-07-24-hermes-tavern-phase518-phase517-lifecycle-coverage-parity-design.md"
PHASE_518_CHECKLIST = PHASE_518_DIR / "2026-07-24-hermes-tavern-phase518-phase517-lifecycle-coverage-parity-checklist.yaml"
PHASE_518_ACCEPTANCE = PHASE_518_DIR / "2026-07-24-hermes-tavern-phase518-phase517-lifecycle-coverage-parity-acceptance.md"
PHASE_520_DIR = REPO_ROOT / "design/codestable/features/2026-07-27-hermes-tavern-phase520-canonical-design-plan-path-parity"
PHASE_520_DESIGN = PHASE_520_DIR / "2026-07-27-hermes-tavern-phase520-canonical-design-plan-path-parity-design.md"
PHASE_520_CHECKLIST = PHASE_520_DIR / "2026-07-27-hermes-tavern-phase520-canonical-design-plan-path-parity-checklist.yaml"
PHASE_520_ACCEPTANCE = PHASE_520_DIR / "2026-07-27-hermes-tavern-phase520-canonical-design-plan-path-parity-acceptance.md"
PHASE_521_DIR = REPO_ROOT / "design/codestable/features/2026-07-28-hermes-tavern-phase521-attention-status-sync-through-phase520"
PHASE_521_DESIGN = PHASE_521_DIR / "2026-07-28-hermes-tavern-phase521-attention-status-sync-through-phase520-design.md"
PHASE_521_CHECKLIST = PHASE_521_DIR / "2026-07-28-hermes-tavern-phase521-attention-status-sync-through-phase520-checklist.yaml"
PHASE_521_ACCEPTANCE = PHASE_521_DIR / "2026-07-28-hermes-tavern-phase521-attention-status-sync-through-phase520-acceptance.md"
PHASE_522_DIR = REPO_ROOT / "design/codestable/features/2026-07-29-hermes-tavern-phase522-attention-status-sync-through-phase521"
PHASE_522_DESIGN = PHASE_522_DIR / "2026-07-29-hermes-tavern-phase522-attention-status-sync-through-phase521-design.md"
PHASE_522_CHECKLIST = PHASE_522_DIR / "2026-07-29-hermes-tavern-phase522-attention-status-sync-through-phase521-checklist.yaml"
PHASE_522_ACCEPTANCE = PHASE_522_DIR / "2026-07-29-hermes-tavern-phase522-attention-status-sync-through-phase521-acceptance.md"
PHASE_523_DIR = REPO_ROOT / "design/codestable/features/2026-07-29-hermes-tavern-phase523-phase522-lifecycle-record-reconciliation"
PHASE_523_DESIGN = PHASE_523_DIR / "2026-07-29-hermes-tavern-phase523-phase522-lifecycle-record-reconciliation-design.md"
PHASE_523_CHECKLIST = PHASE_523_DIR / "2026-07-29-hermes-tavern-phase523-phase522-lifecycle-record-reconciliation-checklist.yaml"
PHASE_523_ACCEPTANCE = PHASE_523_DIR / "2026-07-29-hermes-tavern-phase523-phase522-lifecycle-record-reconciliation-acceptance.md"
PHASE_525_DIR = REPO_ROOT / "design/codestable/features/2026-07-30-hermes-tavern-phase525-phase524-post-commit-record-plan"
PHASE_525_DESIGN = PHASE_525_DIR / "2026-07-30-hermes-tavern-phase525-phase524-post-commit-record-plan-design.md"
PHASE_525_CHECKLIST = PHASE_525_DIR / "2026-07-30-hermes-tavern-phase525-phase524-post-commit-record-plan-checklist.yaml"
PHASE_525_ACCEPTANCE = PHASE_525_DIR / "2026-07-30-hermes-tavern-phase525-phase524-post-commit-record-plan-acceptance.md"
PHASE_526_DIR = REPO_ROOT / "design/codestable/features/2026-07-30-hermes-tavern-phase526-phase525-acceptance-reference-integrity"
PHASE_526_DESIGN = PHASE_526_DIR / "2026-07-30-hermes-tavern-phase526-phase525-acceptance-reference-integrity-design.md"
PHASE_526_CHECKLIST = PHASE_526_DIR / "2026-07-30-hermes-tavern-phase526-phase525-acceptance-reference-integrity-checklist.yaml"
PHASE_526_ACCEPTANCE = PHASE_526_DIR / "2026-07-30-hermes-tavern-phase526-phase525-acceptance-reference-integrity-acceptance.md"
PHASE_526_FEATURE = "2026-07-30-hermes-tavern-phase526-phase525-acceptance-reference-integrity"
PHASE_526_ACCEPTANCE_ARTIFACT = (
    "design/codestable/features/2026-07-30-hermes-tavern-phase526-phase525-acceptance-reference-integrity/"
    "2026-07-30-hermes-tavern-phase526-phase525-acceptance-reference-integrity-acceptance.md"
)
PHASE_526_STATUS_LABEL = "Phase 526 phase525 acceptance reference integrity"
PHASE_527_STATUS_LABEL = "Phase 527 attention status sync through Phase 526"
PHASE_528_STATUS_LABEL = "Phase 528 attention status sync through Phase 527"
PHASE_529_STATUS_LABEL = "Phase 529 attention status sync through Phase 528"
PHASE_530_STATUS_LABEL = "Phase 530 attention status sync through Phase 529"
PHASE_531_STATUS_LABEL = "Phase 531 attention status sync through Phase 530"
PHASE_532_STATUS_LABEL = "Phase 532 attention status sync through Phase 531"
PHASE_533_STATUS_LABEL = "Phase 533 attention status sync through Phase 532"
PHASE_524_DIR = REPO_ROOT / "design/codestable/features/2026-07-29-hermes-tavern-phase524-phase523-lifecycle-record-reconciliation"
PHASE_524_CHECKLIST = PHASE_524_DIR / "2026-07-29-hermes-tavern-phase524-phase523-lifecycle-record-reconciliation-checklist.yaml"
PHASE_525_IMPLEMENTATION_COMMIT = "c8e3fc6"
PHASE_525_IMPLEMENTATION_COMMIT_FULL = "c8e3fc6428081192684323bd47dcf1c939d37db9"
PHASE_525_IMPLEMENTATION_COMMIT_PARENT = "cd24c593087308ddd6a3036def0c2c04a5dad537"
CURRENT_STATUS_PREFIX = "Current status (2026-06-18): All phases 1-533 accepted"
STALE_STATUS_PREFIX = "Current status (2026-06-18): All phases 1-532 accepted"
STALE_PHASE_MARKER = "1-532"
STALE_PHASE_MARKER_EN_DASH = "1–532"
PREVIOUS_STALE_STATUS_PREFIX = "Current status (2026-06-18): All phases 1-531 accepted"
PREVIOUS_STALE_PHASE_MARKER = "1-531"
PREVIOUS_STALE_PHASE_MARKER_EN_DASH = "1–531"
OLDER_STALE_STATUS_PREFIX = "Current status (2026-06-18): All phases 1-518 accepted"
OLDER_STALE_PHASE_MARKER = "1-518"
OLDER_STALE_PHASE_MARKER_EN_DASH = "1–518"
HISTORIC_STALE_PHASE_MARKER = "1-517"
HISTORIC_STALE_PHASE_MARKER_EN_DASH = "1–517"
OLDEST_STALE_PHASE_MARKER = "1-516"
OLDEST_STALE_PHASE_MARKER_EN_DASH = "1–516"
EARLIEST_STALE_PHASE_MARKER = "1-515"
EARLIEST_STALE_PHASE_MARKER_EN_DASH = "1–515"
REQUIRED_PHASE_LABELS = [
    "Phase 168 image settings JSON export",
    "Phase 169 project JSON export surface parity",
    "Phase 170 export command-surface regression",
    "Phase 171 root-design export parity",
    "Phase 172 attention status sync through Phase 171",
    "Phase 173 root-design section 17 import/export summary parity",
    "Phase 174 attention status sync through Phase 173",
    "Phase 175 attention status sync through Phase 174",
    "Phase 176 attention status sync through Phase 175",
    "Phase 177 attention status sync through Phase 176",
    "Phase 178 attention status sync through Phase 177",
    "Phase 179 attention status sync through Phase 178",
    "Phase 180 attention status sync through Phase 179",
    "Phase 181 attention status sync through Phase 180",
    "Phase 182 attention status sync through Phase 181",
    "Phase 183 attention status sync through Phase 182",
    "Phase 184 attention status sync through Phase 183",
    "Phase 185 attention status sync through Phase 184",
    "Phase 186 attention status sync through Phase 185",
    "Phase 187 attention status sync through Phase 186",
    "Phase 188 attention status sync through Phase 187",
    "Phase 189 attention status sync through Phase 188",
    "Phase 190 attention status sync through Phase 189",
    "Phase 191 attention status sync through Phase 190",
    "Phase 192 attention status sync through Phase 191",
    "Phase 193 attention status sync through Phase 192",
    "Phase 194 attention status sync through Phase 193",
    "Phase 195 attention status sync through Phase 194",
    "Phase 196 attention status sync through Phase 195",
    "Phase 197 attention status sync through Phase 196",
    "Phase 198 attention status sync through Phase 197",
    "Phase 199 attention status sync through Phase 198",
    "Phase 200 attention status sync through Phase 199",
    "Phase 201 attention status sync through Phase 200",
    "Phase 202 attention status sync through Phase 201",
    "Phase 203 attention status sync through Phase 202",
    "Phase 204 attention status sync through Phase 203",
    "Phase 205 attention status sync through Phase 204",
    "Phase 206 attention status sync through Phase 205",
    "Phase 207 attention status sync through Phase 206",
    "Phase 208 attention status sync through Phase 207",
    "Phase 209 attention status sync through Phase 208",
    "Phase 210 attention status sync through Phase 209",
    "Phase 211 attention status sync through Phase 210",
    "Phase 212 attention status sync through Phase 211",
    "Phase 213 attention status sync through Phase 212",
    "Phase 214 attention status sync through Phase 213",
    "Phase 215 attention status sync through Phase 214",
    "Phase 216 attention status sync through Phase 215",
    "Phase 217 attention status sync through Phase 216",
    "Phase 218 attention status sync through Phase 217",
    "Phase 219 attention status sync through Phase 218",
    "Phase 220 attention status sync through Phase 219",
    "Phase 221 attention status sync through Phase 220",
    "Phase 222 attention status sync through Phase 221",
    "Phase 223 attention status sync through Phase 222",
    "Phase 224 attention status sync through Phase 223",
    "Phase 225 attention status sync through Phase 224",
    "Phase 226 attention status sync through Phase 225",
    "Phase 227 attention status sync through Phase 226",
    "Phase 228 attention status sync through Phase 227",
    "Phase 229 attention status sync through Phase 228",
    "Phase 230 attention status sync through Phase 229",
    "Phase 231 attention status sync through Phase 230",
    "Phase 232 attention status sync through Phase 231",
    "Phase 233 attention status sync through Phase 232",
    "Phase 234 attention status sync through Phase 233",
    "Phase 235 attention status sync through Phase 234",
    "Phase 236 attention status sync through Phase 235",
    "Phase 237 attention status sync through Phase 236",
    "Phase 238 attention status sync through Phase 237",
    "Phase 239 attention status sync through Phase 238",
    "Phase 240 attention status sync through Phase 239",
    "Phase 241 attention status sync through Phase 240",
    "Phase 242 attention status sync through Phase 241",
    "Phase 243 attention status sync through Phase 242",
    "Phase 244 attention status sync through Phase 243",
    "Phase 245 attention status sync through Phase 244",
    "Phase 246 attention status sync through Phase 245",
    "Phase 247 attention status sync through Phase 246",
    "Phase 248 attention status sync through Phase 247",
    "Phase 249 attention status sync through Phase 248",
    "Phase 250 attention status sync through Phase 249",
    "Phase 251 attention status sync through Phase 250",
    "Phase 252 attention status sync through Phase 251",
    "Phase 253 attention status sync through Phase 252",
    "Phase 254 attention status sync through Phase 253",
    "Phase 255 attention status sync through Phase 254",
    "Phase 256 attention status sync through Phase 255",
    "Phase 257 attention status sync through Phase 256",
    "Phase 258 attention status sync through Phase 257",
    "Phase 259 attention status sync through Phase 258",
    "Phase 260 attention status sync through Phase 259",
    "Phase 261 attention status sync through Phase 260",
    "Phase 262 attention status sync through Phase 261",
    "Phase 263 attention status sync through Phase 262",
    "Phase 264 attention status sync through Phase 263",
    "Phase 265 attention status sync through Phase 264",
    "Phase 266 attention status sync through Phase 265",
    "Phase 267 attention status sync through Phase 266",
    "Phase 268 attention status sync through Phase 267",
    "Phase 269 attention status sync through Phase 268",
    "Phase 270 attention status sync through Phase 269",
    "Phase 271 attention status sync through Phase 270",
    "Phase 272 attention status sync through Phase 271",
    "Phase 273 attention status sync through Phase 272",
    "Phase 274 attention status sync through Phase 273",
    "Phase 275 attention status sync through Phase 274",
    "Phase 276 attention status sync through Phase 275",
    "Phase 277 attention status sync through Phase 276",
    "Phase 278 attention status sync through Phase 277",
    "Phase 279 attention status sync through Phase 278",
    "Phase 280 attention status sync through Phase 279",
    "Phase 281 attention status sync through Phase 280",
    "Phase 282 attention status sync through Phase 281",
    "Phase 283 attention status sync through Phase 282",
    "Phase 284 attention status sync through Phase 283",
    "Phase 285 attention status sync through Phase 284",
    "Phase 286 attention status sync through Phase 285",
    "Phase 287 attention status sync through Phase 286",
    "Phase 288 attention status sync through Phase 287",
    "Phase 289 attention status sync through Phase 288",
    "Phase 290 attention status sync through Phase 289",
    "Phase 291 attention status sync through Phase 290",
    "Phase 292 attention status sync through Phase 291",
    "Phase 293 attention status sync through Phase 292",
    "Phase 294 attention status sync through Phase 293",
    "Phase 295 attention status sync through Phase 294",
    "Phase 296 attention status sync through Phase 295",
    "Phase 297 attention status sync through Phase 296",
    "Phase 298 attention status sync through Phase 297",
    "Phase 299 attention status sync through Phase 298",
    "Phase 300 attention status sync through Phase 299",
    "Phase 301 attention status sync through Phase 300",
    "Phase 302 attention status sync through Phase 301",
    "Phase 303 attention status sync through Phase 302",
    "Phase 304 attention status sync through Phase 303",
    "Phase 305 attention status sync through Phase 304",
    "Phase 306 attention status sync through Phase 305",
    "Phase 307 attention status sync through Phase 306",
    "Phase 308 attention status sync through Phase 307",
    "Phase 309 attention status sync through Phase 308",
    "Phase 310 attention status sync through Phase 309",
    "Phase 311 attention status sync through Phase 310",
    "Phase 312 attention status sync through Phase 311",
    "Phase 313 attention status sync through Phase 312",
    "Phase 314 attention status sync through Phase 313",
    "Phase 315 attention status sync through Phase 314",
    "Phase 316 attention status sync through Phase 315",
    "Phase 317 attention status sync through Phase 316",
    "Phase 318 attention status sync through Phase 317",
    "Phase 319 attention status sync through Phase 318",
    "Phase 320 attention status sync through Phase 319",
    "Phase 321 attention status sync through Phase 320",
    "Phase 322 attention status sync through Phase 321",
    "Phase 323 attention status sync through Phase 322",
    "Phase 324 attention status sync through Phase 323",
    "Phase 325 attention status sync through Phase 324",
    "Phase 326 attention status sync through Phase 325",
    "Phase 327 attention status sync through Phase 326",
    "Phase 328 attention status sync through Phase 327",
    "Phase 329 attention status sync through Phase 328",
    "Phase 330 attention status sync through Phase 329",
    "Phase 331 attention status sync through Phase 330",
    "Phase 332 attention status sync through Phase 331",
    "Phase 333 attention status sync through Phase 332",
    "Phase 334 attention status sync through Phase 333",
    "Phase 335 attention status sync through Phase 334",
    "Phase 336 attention status sync through Phase 335",
    "Phase 337 attention status sync through Phase 336",
    "Phase 338 attention status sync through Phase 337",
    "Phase 339 attention status sync through Phase 338",
    "Phase 340 attention status sync through Phase 339",
    "Phase 341 attention status sync through Phase 340",
    "Phase 342 attention status sync through Phase 341",
    "Phase 343 attention status sync through Phase 342",
    "Phase 344 attention status sync through Phase 343",
    "Phase 345 attention status sync through Phase 344",
    "Phase 346 attention status sync through Phase 345",
    "Phase 347 attention status sync through Phase 346",
    "Phase 348 attention status sync through Phase 347",
    "Phase 349 attention status sync through Phase 348",
    "Phase 350 attention status sync through Phase 349",
    "Phase 351 attention status sync through Phase 350",
    "Phase 352 attention status sync through Phase 351",
    "Phase 353 attention status sync through Phase 352",
    "Phase 354 attention status sync through Phase 353",
    "Phase 355 attention status sync through Phase 354",
    "Phase 356 attention status sync through Phase 355",
    "Phase 357 attention status sync through Phase 356",
    "Phase 358 attention status sync through Phase 357",
    "Phase 359 attention status sync through Phase 358",
    "Phase 360 attention status sync through Phase 359",
    "Phase 361 attention status sync through Phase 360",
    "Phase 362 attention status sync through Phase 361",
    "Phase 363 attention status sync through Phase 362",
    "Phase 364 attention status sync through Phase 363",
    "Phase 365 attention status sync through Phase 364",
    "Phase 366 attention status sync through Phase 365",
    "Phase 367 attention status sync through Phase 366",
    "Phase 368 attention status sync through Phase 367",
    "Phase 369 attention status sync through Phase 368",
    "Phase 370 attention status sync through Phase 369",
    "Phase 371 attention status sync through Phase 370",
    "Phase 372 attention status sync through Phase 371",
    "Phase 373 attention status sync through Phase 372",
    "Phase 374 attention status sync through Phase 373",
    "Phase 375 attention status sync through Phase 374",
    "Phase 376 attention status sync through Phase 375",
    "Phase 377 attention status sync through Phase 376",
    "Phase 378 attention status sync through Phase 377",
    "Phase 379 attention status sync through Phase 378",
    "Phase 380 attention status sync through Phase 379",
    "Phase 381 attention status sync through Phase 380",
    "Phase 382 attention status sync through Phase 381",
    "Phase 383 attention status sync through Phase 382",
    "Phase 384 attention status sync through Phase 383",
    "Phase 385 attention status sync through Phase 384",
    "Phase 386 attention status sync through Phase 385",
    "Phase 387 attention status sync through Phase 386",
    "Phase 388 attention status sync through Phase 387",
    "Phase 389 attention status sync through Phase 388",
    "Phase 390 attention status sync through Phase 389",
    "Phase 391 attention status sync through Phase 390",
    "Phase 392 attention status sync through Phase 391",
    "Phase 393 attention status sync through Phase 392",
    "Phase 394 attention status sync through Phase 393",
    "Phase 395 attention status sync through Phase 394",
    "Phase 396 attention status sync through Phase 395",
    "Phase 397 attention status sync through Phase 396",
    "Phase 398 attention status sync through Phase 397",
    "Phase 399 attention status sync through Phase 398",
    "Phase 400 attention status sync through Phase 399",
    "Phase 401 attention status sync through Phase 400",
    "Phase 402 attention status sync through Phase 401",
    "Phase 403 attention status sync through Phase 402",
    "Phase 404 attention status sync through Phase 403",
    "Phase 405 attention status sync through Phase 404",
    "Phase 406 attention status sync through Phase 405",
    "Phase 407 attention status sync through Phase 406",
    "Phase 408 attention status sync through Phase 407",
    "Phase 409 attention status sync through Phase 408",
    "Phase 410 attention status sync through Phase 409",
    "Phase 411 attention status sync through Phase 410",
    "Phase 412 attention status sync through Phase 411",
    "Phase 413 attention status sync through Phase 412",
    "Phase 414 attention status sync through Phase 413",
    "Phase 415 attention status sync through Phase 414",
    "Phase 416 attention status sync through Phase 415",
    "Phase 417 attention status sync through Phase 416",
    "Phase 418 attention status sync through Phase 417",
    "Phase 419 attention status sync through Phase 418",
    "Phase 420 attention status sync through Phase 419",
    "Phase 421 attention status sync through Phase 420",
    "Phase 422 attention status sync through Phase 421",
    "Phase 423 attention status sync through Phase 422",
    "Phase 424 attention status sync through Phase 423",
    "Phase 425 attention status sync through Phase 424",
    "Phase 426 attention status sync through Phase 425",
    "Phase 427 attention status sync through Phase 426",
    "Phase 428 attention status sync through Phase 427",
    "Phase 429 attention status sync through Phase 428",
    "Phase 430 attention status sync through Phase 429",
    "Phase 431 attention status sync through Phase 430",
    "Phase 432 attention status sync through Phase 431",
    "Phase 433 attention status sync through Phase 432",
    "Phase 434 attention status sync through Phase 433",
    "Phase 435 attention status sync through Phase 434",
    "Phase 436 attention status sync through Phase 435",
    "Phase 437 attention status sync through Phase 436",
    "Phase 438 attention status sync through Phase 437",
    "Phase 439 attention status sync through Phase 438",
    "Phase 440 attention status sync through Phase 439",
    "Phase 441 attention status sync through Phase 440",
    "Phase 442 attention status sync through Phase 441",
    "Phase 443 attention status sync through Phase 442",
    "Phase 444 attention status sync through Phase 443",
    "Phase 445 attention status sync through Phase 444",
    "Phase 446 attention status sync through Phase 445",
    "Phase 447 attention status sync through Phase 446",
    "Phase 448 attention status sync through Phase 447",
    "Phase 449 attention status sync through Phase 448",
    "Phase 450 attention status sync through Phase 449",
    "Phase 451 attention status sync through Phase 450",
    "Phase 452 attention status sync through Phase 451",
    "Phase 453 attention status sync through Phase 452",
    "Phase 454 attention status sync through Phase 453",
    "Phase 455 attention status sync through Phase 454",
    "Phase 456 attention status sync through Phase 455",
    "Phase 457 attention status sync through Phase 456",
    "Phase 458 attention status sync through Phase 457",
    "Phase 459 attention status sync through Phase 458",
    "Phase 460 attention status sync through Phase 459",
    "Phase 461 attention status sync through Phase 460",
    "Phase 462 attention status sync through Phase 461",
    "Phase 463 attention status sync through Phase 462",
    "Phase 464 attention status sync through Phase 463",
    "Phase 465 attention status sync through Phase 464",
    "Phase 466 attention status sync through Phase 465",
    "Phase 467 attention status sync through Phase 466",
    "Phase 468 attention status sync through Phase 467",
    "Phase 469 attention status sync through Phase 468",
    "Phase 470 attention status sync through Phase 469",
    "Phase 471 attention status sync through Phase 470",
    "Phase 472 attention status sync through Phase 471",
    "Phase 473 attention status sync through Phase 472",
    "Phase 474 attention status sync through Phase 473",
    "Phase 475 attention status sync through Phase 474",
    "Phase 476 attention status sync through Phase 475",
    "Phase 477 attention status sync through Phase 476",
    "Phase 478 attention status sync through Phase 477",
    "Phase 479 attention status sync through Phase 478",
    "Phase 480 attention status sync through Phase 479",
    "Phase 481 attention status sync through Phase 480",
    "Phase 482 attention status sync through Phase 481",
    "Phase 483 attention status sync through Phase 482",
    "Phase 484 attention status sync through Phase 483",
    "Phase 485 attention status sync through Phase 484",
    "Phase 486 attention status sync through Phase 485",
    "Phase 487 attention status sync through Phase 486",
    "Phase 488 CodeStable verification command parity",
    "Phase 489 attention status sync through Phase 488",
    "Phase 490 attention status sync through Phase 489",
    "Phase 491 attention status sync through Phase 490",
    "Phase 492 attention status sync through Phase 491",
    "Phase 493 attention status sync through Phase 492",
    "Phase 494 attention status sync through Phase 493",
    "Phase 495 attention status sync through Phase 494",
    "Phase 496 attention status sync through Phase 495",
    "Phase 497 attention status sync through Phase 496",
    "Phase 498 attention status sync through Phase 497",
    "Phase 499 attention status sync through Phase 498",
    "Phase 500 attention status sync through Phase 499",
    "Phase 501 attention status sync through Phase 500",
    "Phase 502 attention status sync through Phase 501",
    "Phase 503 attention status sync through Phase 502",
    "Phase 504 attention status sync through Phase 503",
    "Phase 505 attention status sync through Phase 504",
    "Phase 506 attention status sync through Phase 505",
    "Phase 507 attention status sync through Phase 506",
    "Phase 508 attention status sync through Phase 507",
    "Phase 509 attention status sync through Phase 508",
    "Phase 510 attention status sync through Phase 509",
    "Phase 511 attention status sync through Phase 510",
    "Phase 512 attention status sync through Phase 511",
    "Phase 513 attention status sync through Phase 512",
    "Phase 514 attention status sync through Phase 513",
    "Phase 515 attention status sync through Phase 514",
    "Phase 516 attention status sync through Phase 515",
    "Phase 517 attention status sync through Phase 516",
    "Phase 518 phase517 lifecycle coverage parity",
    "Phase 519 phase518 lifecycle record reconciliation",
    "Phase 520 canonical design-plan path parity",
    "Phase 521 attention status sync through Phase 520",
    "Phase 522 attention status sync through Phase 521",
    "Phase 523 phase522 lifecycle record reconciliation",
    "Phase 524 phase523 lifecycle record reconciliation",
    "Phase 525 phase524 post-commit record plan",
    "Phase 526 phase525 acceptance reference integrity",
    "Phase 527 attention status sync through Phase 526",
    "Phase 528 attention status sync through Phase 527",
    "Phase 529 attention status sync through Phase 528",
    "Phase 530 attention status sync through Phase 529",
    "Phase 531 attention status sync through Phase 530",
    "Phase 532 attention status sync through Phase 531",
    "Phase 533 attention status sync through Phase 532",
]
FINAL_STATUS_SUFFIX = "Phase 516 attention status sync through Phase 515, Phase 517 attention status sync through Phase 516, Phase 518 phase517 lifecycle coverage parity, Phase 519 phase518 lifecycle record reconciliation, Phase 520 canonical design-plan path parity, Phase 521 attention status sync through Phase 520, Phase 522 attention status sync through Phase 521, Phase 523 phase522 lifecycle record reconciliation, Phase 524 phase523 lifecycle record reconciliation, Phase 525 phase524 post-commit record plan, Phase 526 phase525 acceptance reference integrity, Phase 527 attention status sync through Phase 526, Phase 528 attention status sync through Phase 527, Phase 529 attention status sync through Phase 528, Phase 530 attention status sync through Phase 529, Phase 531 attention status sync through Phase 530, Phase 532 attention status sync through Phase 531, and Phase 533 attention status sync through Phase 532."


def test_status_sync_checklists_have_expected_lifecycle_contract():
    for phase, checklist_path in LIFECYCLE_CHECKLISTS.items():
        checklist = yaml.safe_load(checklist_path.read_text(encoding="utf-8"))

        assert checklist["status"] == "accepted", f"Phase {phase} root is not accepted"
        assert all(step.get("status") == "done" for step in checklist["steps"])
        assert all(check.get("status") == "passed" for check in checklist["checks"])

        controller_steps = [
            step for step in checklist["steps"] if step.get("id") == "controller-verification"
        ]
        assert len(controller_steps) == 1
        evidence = controller_steps[0].get("evidence")
        assert isinstance(evidence, str) and evidence.strip()

    phase_514_checklist = yaml.safe_load(PHASE_514_CHECKLIST.read_text(encoding="utf-8"))
    assert phase_514_checklist["status"] == "accepted"
    phase_514_steps = {step["id"]: step for step in phase_514_checklist["steps"]}
    assert phase_514_steps["advance-attention-and-test"]["status"] == "done"
    evidence = phase_514_steps["advance-attention-and-test"].get("evidence")
    assert isinstance(evidence, str) and evidence.strip()
    assert phase_514_steps["controller-verification"]["status"] == "done"
    controller_evidence = phase_514_steps["controller-verification"].get("evidence")
    assert isinstance(controller_evidence, str) and controller_evidence.strip()
    assert all(check.get("status") == "passed" for check in phase_514_checklist["checks"])

    phase_515_checklist = yaml.safe_load(PHASE_515_CHECKLIST.read_text(encoding="utf-8"))
    assert phase_515_checklist["status"] == "accepted"
    assert all(step.get("status") == "done" for step in phase_515_checklist["steps"])
    assert all(check.get("status") == "passed" for check in phase_515_checklist["checks"])
    phase_515_steps = {step["id"]: step for step in phase_515_checklist["steps"]}
    assert phase_515_steps["controller-verification"]["status"] == "done"
    controller_evidence = phase_515_steps["controller-verification"].get("evidence")
    assert isinstance(controller_evidence, str) and controller_evidence.strip()

    phase_516_checklist = yaml.safe_load(PHASE_516_CHECKLIST.read_text(encoding="utf-8"))
    assert phase_516_checklist["status"] == "accepted"
    assert all(step.get("status") == "done" for step in phase_516_checklist["steps"])
    assert all(check.get("status") == "passed" for check in phase_516_checklist["checks"])
    phase_516_steps = {step["id"]: step for step in phase_516_checklist["steps"]}
    controller_evidence = phase_516_steps["controller-verification"].get("evidence")
    assert isinstance(controller_evidence, str) and controller_evidence.strip()

    phase_517_checklist = yaml.safe_load(PHASE_517_CHECKLIST.read_text(encoding="utf-8"))
    assert phase_517_checklist["status"] == "accepted"
    assert all(step.get("status") == "done" for step in phase_517_checklist["steps"])
    assert all(check.get("status") == "passed" for check in phase_517_checklist["checks"])
    phase_517_steps = {step["id"]: step for step in phase_517_checklist["steps"]}
    controller_evidence = phase_517_steps["controller-verification"].get("evidence")
    assert isinstance(controller_evidence, str) and controller_evidence.strip()

    phase_518_design_text = PHASE_518_DESIGN.read_text(encoding="utf-8")
    phase_518_checklist_text = PHASE_518_CHECKLIST.read_text(encoding="utf-8")
    phase_518_design = yaml.safe_load(phase_518_design_text.split("---", 2)[1])
    phase_518_checklist = yaml.safe_load(phase_518_checklist_text)
    phase_518_acceptance = yaml.safe_load(
        PHASE_518_ACCEPTANCE.read_text(encoding="utf-8").split("---", 2)[1]
    )

    expected_phase_518_feature = "2026-07-24-hermes-tavern-phase518-phase517-lifecycle-coverage-parity"
    assert {
        phase_518_design["feature"],
        phase_518_checklist["feature"],
        phase_518_acceptance["feature"],
    } == {expected_phase_518_feature}
    assert phase_518_design["status"] == "approved"
    assert phase_518_design["parent_verification_status"] == "verified"
    assert phase_518_design["acceptance_state"] == "accepted"
    assert phase_518_checklist["status"] == phase_518_acceptance["status"] == "accepted"
    assert phase_518_acceptance["doc_type"] == "feature-acceptance"
    assert all(step.get("status") == "done" for step in phase_518_checklist["steps"])
    assert all(check.get("status") == "passed" for check in phase_518_checklist["checks"])
    assert "pending_parent_verification" not in phase_518_design_text
    assert "no acceptance artifact" not in phase_518_design_text.lower()
    assert "without acceptance artifact" not in phase_518_checklist_text.lower()


def test_phase520_accepted_closeout_has_controller_evidence():
    phase_520_design_text = PHASE_520_DESIGN.read_text(encoding="utf-8")
    phase_520_design = yaml.safe_load(phase_520_design_text.split("---", 2)[1])
    phase_520_checklist = yaml.safe_load(PHASE_520_CHECKLIST.read_text(encoding="utf-8"))
    phase_520_acceptance = yaml.safe_load(
        PHASE_520_ACCEPTANCE.read_text(encoding="utf-8").split("---", 2)[1]
    )

    expected_feature = "2026-07-27-hermes-tavern-phase520-canonical-design-plan-path-parity"
    assert {
        phase_520_design["feature"],
        phase_520_checklist["feature"],
        phase_520_acceptance["feature"],
    } == {expected_feature}
    assert phase_520_design["status"] == "approved"
    assert phase_520_design["parent_verification_status"] == "completed"
    assert phase_520_design["acceptance_state"] == "accepted"
    assert phase_520_checklist["status"] == "accepted"
    assert phase_520_acceptance["doc_type"] == "feature-acceptance"
    assert phase_520_acceptance["status"] == "accepted"
    assert str(phase_520_acceptance["accepted_at"]) == "2026-07-28"
    assert phase_520_acceptance["audit_state"] == "passed"
    assert phase_520_acceptance["controller_verification_state"] == "completed"
    assert all(step.get("status") == "done" for step in phase_520_checklist["steps"])
    assert all(check.get("status") == "passed" for check in phase_520_checklist["checks"])
    assert "must exclude Phase 521" in phase_520_design_text
    assert "Phase 521" not in PHASE_520_ACCEPTANCE.read_text(encoding="utf-8")


def test_phase521_accepted_closeout_has_controller_evidence():
    phase_521_design_text = PHASE_521_DESIGN.read_text(encoding="utf-8")
    phase_521_design = yaml.safe_load(phase_521_design_text.split("---", 2)[1])
    phase_521_checklist = yaml.safe_load(PHASE_521_CHECKLIST.read_text(encoding="utf-8"))
    phase_521_acceptance = yaml.safe_load(
        PHASE_521_ACCEPTANCE.read_text(encoding="utf-8").split("---", 2)[1]
    )

    expected_feature = "2026-07-28-hermes-tavern-phase521-attention-status-sync-through-phase520"
    assert {
        phase_521_design["feature"],
        phase_521_checklist["feature"],
        phase_521_acceptance["feature"],
    } == {
        expected_feature
    }
    assert phase_521_design["status"] == "approved"
    assert phase_521_design["parent_verification_status"] == "completed"
    assert phase_521_design["acceptance_state"] == "accepted"
    assert phase_521_checklist["status"] == "accepted"
    assert phase_521_acceptance["doc_type"] == "feature-acceptance"
    assert phase_521_acceptance["status"] == "accepted"
    assert str(phase_521_acceptance["accepted_at"]) == "2026-07-28"
    assert phase_521_acceptance["controller_verification_state"] == "completed"
    assert all(step.get("status") == "done" for step in phase_521_checklist["steps"])
    assert all(check.get("status") == "passed" for check in phase_521_checklist["checks"])
    assert "pending independent controller verification" not in phase_521_design_text



def test_phase522_accepted_lifecycle_records_are_consistent():
    phase_522_design_text = PHASE_522_DESIGN.read_text(encoding="utf-8")
    phase_522_checklist_text = PHASE_522_CHECKLIST.read_text(encoding="utf-8")
    phase_522_acceptance_text = PHASE_522_ACCEPTANCE.read_text(encoding="utf-8")
    phase_522_design = yaml.safe_load(phase_522_design_text.split("---", 2)[1])
    phase_522_checklist = yaml.safe_load(phase_522_checklist_text)
    phase_522_acceptance = yaml.safe_load(phase_522_acceptance_text.split("---", 2)[1])

    expected_feature = "2026-07-29-hermes-tavern-phase522-attention-status-sync-through-phase521"
    assert {
        phase_522_design["feature"],
        phase_522_checklist["feature"],
        phase_522_acceptance["feature"],
    } == {expected_feature}
    assert phase_522_design["status"] == "approved"
    assert phase_522_design["parent_verification_status"] == "completed"
    assert phase_522_design["acceptance_state"] == "accepted"
    assert phase_522_checklist["status"] == "accepted"
    assert phase_522_checklist["workflow_status"] == "accepted"
    assert phase_522_checklist["acceptance_state"] == "accepted"
    assert phase_522_checklist["parent_verification_completed"] is True
    assert phase_522_checklist["acceptance_md_present"] is True
    assert phase_522_acceptance["doc_type"] == "feature-acceptance"
    assert phase_522_acceptance["status"] == "accepted"
    assert phase_522_acceptance["audit_state"] == "passed"
    assert phase_522_acceptance["controller_verification_state"] == "completed"
    assert all(step.get("status") == "done" for step in phase_522_checklist["steps"])
    assert all(check.get("status") == "passed" for check in phase_522_checklist["checks"])

    phase_522_history = "\n".join(
        (phase_522_design_text, phase_522_checklist_text, phase_522_acceptance_text)
    ).lower()
    for artifact_text in (
        phase_522_design_text,
        phase_522_checklist_text,
        phase_522_acceptance_text,
    ):
        assert "final policy-aligned architect" in artifact_text.lower()
        assert "returned pass" in artifact_text.lower()
    for stale_phrase in (
        "will require a final policy-aligned architect pass before committing",
        "remains the commit gate",
        "before commit",
        "commit and push require the final policy-aligned architect pass review",
    ):
        assert stale_phrase not in phase_522_history


def test_phase523_accepted_lifecycle_records_are_consistent():
    phase_523_design_text = PHASE_523_DESIGN.read_text(encoding="utf-8")
    phase_523_checklist_text = PHASE_523_CHECKLIST.read_text(encoding="utf-8")
    phase_523_acceptance_text = PHASE_523_ACCEPTANCE.read_text(encoding="utf-8")
    phase_523_design = yaml.safe_load(phase_523_design_text.split("---", 2)[1])
    phase_523_checklist = yaml.safe_load(phase_523_checklist_text)
    phase_523_acceptance = yaml.safe_load(phase_523_acceptance_text.split("---", 2)[1])

    expected_feature = "2026-07-29-hermes-tavern-phase523-phase522-lifecycle-record-reconciliation"
    assert {
        phase_523_design["feature"],
        phase_523_checklist["feature"],
        phase_523_acceptance["feature"],
    } == {expected_feature}
    assert phase_523_design["status"] == "approved"
    assert phase_523_design["parent_verification_completed"] is True
    assert phase_523_design["acceptance_state"] == "accepted"
    assert phase_523_checklist["status"] == "accepted"
    assert phase_523_checklist["lifecycle_status"] == "accepted"
    assert phase_523_checklist["workflow_status"] == "accepted"
    assert phase_523_checklist["acceptance_state"] == "accepted"
    assert phase_523_checklist["parent_verification_completed"] is True
    assert phase_523_checklist["controller_review_completed"] is True
    assert phase_523_checklist["worker_commit_or_push_performed"] is False
    assert phase_523_checklist["parent_commit_or_push_performed"] is True
    assert phase_523_checklist["acceptance_md_present"] is True
    assert phase_523_acceptance["doc_type"] == "feature-acceptance"
    assert phase_523_acceptance["status"] == "accepted"
    assert phase_523_acceptance["audit_state"] == "passed"
    assert phase_523_acceptance["controller_review_completed"] is True
    assert phase_523_acceptance["lifecycle_promotion"] == "completed"
    assert all(step.get("status") == "done" for step in phase_523_checklist["steps"])
    assert all(check.get("status") == "passed" for check in phase_523_checklist["checks"])


def test_phase524_accepted_lifecycle_records_are_consistent():
    phase_524_dir = REPO_ROOT / "design/codestable/features/2026-07-29-hermes-tavern-phase524-phase523-lifecycle-record-reconciliation"
    phase_524_design_text = (phase_524_dir / "2026-07-29-hermes-tavern-phase524-phase523-lifecycle-record-reconciliation-design.md").read_text(encoding="utf-8")
    phase_524_checklist_text = (phase_524_dir / "2026-07-29-hermes-tavern-phase524-phase523-lifecycle-record-reconciliation-checklist.yaml").read_text(encoding="utf-8")
    phase_524_acceptance_text = (phase_524_dir / "2026-07-29-hermes-tavern-phase524-phase523-lifecycle-record-reconciliation-acceptance.md").read_text(encoding="utf-8")
    phase_524_design = yaml.safe_load(phase_524_design_text.split("---", 2)[1])
    phase_524_checklist = yaml.safe_load(phase_524_checklist_text)
    phase_524_acceptance = yaml.safe_load(phase_524_acceptance_text.split("---", 2)[1])

    expected_feature = "2026-07-29-hermes-tavern-phase524-phase523-lifecycle-record-reconciliation"
    assert {
        phase_524_design["feature"],
        phase_524_checklist["feature"],
        phase_524_acceptance["feature"],
    } == {expected_feature}
    assert phase_524_design["status"] == "approved"
    assert phase_524_design["acceptance_state"] == "accepted"
    assert phase_524_design["parent_verification_completed"] is True
    assert phase_524_checklist["status"] == "accepted"
    assert phase_524_checklist["lifecycle_status"] == "accepted"
    assert phase_524_checklist["workflow_status"] == "accepted"
    assert phase_524_checklist["acceptance_state"] == "accepted"
    assert phase_524_checklist["parent_verification_completed"] is True
    assert phase_524_checklist["worker_commit_or_push_performed"] is False
    assert phase_524_checklist["parent_commit_or_push_performed"] is True
    assert phase_524_acceptance["status"] == "accepted"
    assert phase_524_acceptance["acceptance_state"] == "accepted"
    assert phase_524_acceptance["parent_verification_completed"] is True
    assert phase_524_acceptance["lifecycle_promotion"] == "completed"
    assert all(step.get("status") == "done" for step in phase_524_checklist["steps"])
    assert all(check.get("status") == "passed" for check in phase_524_checklist["checks"])
    assert "At this review point no Phase 524 commit or push has occurred." in phase_524_acceptance_text


def test_phase525_accepted_lifecycle_records_current_truth():
    phase_525_design_text = PHASE_525_DESIGN.read_text(encoding="utf-8")
    phase_525_checklist_text = PHASE_525_CHECKLIST.read_text(encoding="utf-8")
    phase_525_acceptance_text = PHASE_525_ACCEPTANCE.read_text(encoding="utf-8")
    phase_525_design = yaml.safe_load(phase_525_design_text.split("---", 2)[1])
    phase_525_checklist = yaml.safe_load(phase_525_checklist_text)
    phase_525_acceptance = yaml.safe_load(phase_525_acceptance_text.split("---", 2)[1])

    expected_feature = "2026-07-30-hermes-tavern-phase525-phase524-post-commit-record-plan"
    assert {
        phase_525_design["feature"],
        phase_525_checklist["feature"],
        phase_525_acceptance["feature"],
    } == {expected_feature}
    assert phase_525_design["status"] == "approved"
    assert phase_525_design["implementation_ready"] is True
    assert phase_525_design["implementation_commit"] == PHASE_525_IMPLEMENTATION_COMMIT
    assert phase_525_design["implementation_commit_full"] == PHASE_525_IMPLEMENTATION_COMMIT_FULL
    assert phase_525_design["implementation_commit_parent"] == PHASE_525_IMPLEMENTATION_COMMIT_PARENT
    assert phase_525_design["phase_524_parent_commit_or_push_performed"] is True
    assert phase_525_design["parent_verification_completed"] is True
    assert phase_525_design["controller_review_completed"] is True
    assert phase_525_design["acceptance_state"] == "accepted"

    assert phase_525_checklist["status"] == "accepted"
    assert phase_525_checklist["lifecycle_status"] == "accepted"
    assert phase_525_checklist["workflow_status"] == "accepted"
    assert phase_525_checklist["acceptance_state"] == "accepted"
    assert phase_525_checklist["implementation_ready"] is True
    assert phase_525_checklist["implementation_commit"] == PHASE_525_IMPLEMENTATION_COMMIT
    assert phase_525_checklist["implementation_commit_full"] == PHASE_525_IMPLEMENTATION_COMMIT_FULL
    assert phase_525_checklist["implementation_commit_parent"] == PHASE_525_IMPLEMENTATION_COMMIT_PARENT
    assert phase_525_checklist["phase_524_parent_commit_or_push_performed"] is True
    assert phase_525_checklist["parent_verification_completed"] is True
    assert phase_525_checklist["controller_review_completed"] is True
    assert phase_525_checklist["worker_commit_or_push_performed"] is False
    assert phase_525_checklist["parent_commit_or_push_performed"] is True
    assert phase_525_checklist["acceptance_md_present"] is True
    assert all(step.get("status") == "done" for step in phase_525_checklist["steps"])
    assert all(check.get("status") == "passed" for check in phase_525_checklist["checks"])

    assert phase_525_acceptance["status"] == "accepted"
    assert phase_525_acceptance["accepted_at"] == date(2026, 7, 30)
    assert phase_525_acceptance["implementation_commit"] == PHASE_525_IMPLEMENTATION_COMMIT
    assert phase_525_acceptance["implementation_commit_full"] == PHASE_525_IMPLEMENTATION_COMMIT_FULL
    assert phase_525_acceptance["implementation_commit_parent"] == PHASE_525_IMPLEMENTATION_COMMIT_PARENT
    assert phase_525_acceptance["phase_524_parent_commit_or_push_performed"] is True
    assert phase_525_acceptance["acceptance_state"] == "accepted"
    assert phase_525_acceptance["audit_state"] == "passed"
    assert phase_525_acceptance["parent_verification_completed"] is True
    assert phase_525_acceptance["controller_review_completed"] is True
    assert phase_525_acceptance["lifecycle_promotion"] == "completed"
    assert "Controller completed parent verification and lifecycle review on 2026-07-30." in phase_525_acceptance_text
    assert "— 20 passed." in phase_525_acceptance_text
    assert "No final independent Controller review is pending" in phase_525_acceptance_text

    phase_524_checklist = yaml.safe_load(PHASE_524_CHECKLIST.read_text(encoding="utf-8"))
    assert phase_524_checklist["status"] == "accepted"
    assert phase_524_checklist["worker_commit_or_push_performed"] is False
    assert phase_524_checklist["parent_commit_or_push_performed"] is True

    resolved_commit = subprocess.run(
        ["git", "rev-parse", f"{PHASE_525_IMPLEMENTATION_COMMIT}^{{commit}}"],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    resolved_parent = subprocess.run(
        ["git", "show", "-s", "--format=%P", PHASE_525_IMPLEMENTATION_COMMIT],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    assert resolved_commit == PHASE_525_IMPLEMENTATION_COMMIT_FULL
    assert resolved_parent == PHASE_525_IMPLEMENTATION_COMMIT_PARENT
    assert subprocess.run(
        ["git", "merge-base", "--is-ancestor", PHASE_525_IMPLEMENTATION_COMMIT_FULL, "HEAD"],
        cwd=REPO_ROOT,
    ).returncode == 0

    phase_524_acceptance = (
        REPO_ROOT
        / "design/codestable/features/2026-07-29-hermes-tavern-phase524-phase523-lifecycle-record-reconciliation"
        / "2026-07-29-hermes-tavern-phase524-phase523-lifecycle-record-reconciliation-acceptance.md"
    ).read_text(encoding="utf-8")
    assert "At this review point no Phase 524 commit or push has occurred." in phase_524_acceptance

    status = next(
        line
        for line in ATTENTION_DOC.read_text(encoding="utf-8").splitlines()
        if re.match(r"^\s*-\s*Current status ", line)
    )
    assert "Phase 525 phase524 post-commit record plan" in status
    assert status.count("Phase 525 phase524 post-commit record plan") == 1


def test_phase525_checklist_acceptance_artifact_reference_is_exact_and_accepted():
    phase_525_checklist = yaml.safe_load(PHASE_525_CHECKLIST.read_text(encoding="utf-8"))
    expected_acceptance_artifact = (
        "design/codestable/features/2026-07-30-hermes-tavern-phase525-phase524-post-commit-record-plan/"
        "2026-07-30-hermes-tavern-phase525-phase524-post-commit-record-plan-acceptance.md"
    )

    assert phase_525_checklist["acceptance_artifact"] == expected_acceptance_artifact

    acceptance_artifact = (REPO_ROOT / phase_525_checklist["acceptance_artifact"]).resolve()
    assert acceptance_artifact.is_file()

    acceptance_frontmatter = yaml.safe_load(
        acceptance_artifact.read_text(encoding="utf-8").split("---", 2)[1]
    )
    assert acceptance_frontmatter["doc_type"] == "feature-acceptance"
    assert acceptance_frontmatter["feature"] == phase_525_checklist["feature"]
    assert acceptance_frontmatter["status"] == "accepted"


def test_phase526_static_test_preparation_has_exact_artifact_identity():
    phase_526_design_text = PHASE_526_DESIGN.read_text(encoding="utf-8")
    phase_526_checklist_text = PHASE_526_CHECKLIST.read_text(encoding="utf-8")
    phase_526_acceptance_text = PHASE_526_ACCEPTANCE.read_text(encoding="utf-8")
    phase_526_design = yaml.safe_load(phase_526_design_text.split("---", 2)[1])
    phase_526_checklist = yaml.safe_load(phase_526_checklist_text)
    phase_526_acceptance = yaml.safe_load(phase_526_acceptance_text.split("---", 2)[1])

    assert {
        phase_526_design["feature"],
        phase_526_checklist["feature"],
        phase_526_acceptance["feature"],
    } == {PHASE_526_FEATURE}
    assert PHASE_526_CHECKLIST.is_file()
    assert PHASE_526_ACCEPTANCE.is_file()
    assert phase_526_checklist["acceptance_artifact"] == PHASE_526_ACCEPTANCE_ARTIFACT
    assert (REPO_ROOT / phase_526_checklist["acceptance_artifact"]).resolve() == PHASE_526_ACCEPTANCE.resolve()
    assert phase_526_acceptance["doc_type"] == "feature-acceptance"

    assert phase_526_design["status"] == "approved"
    assert phase_526_checklist["acceptance_md_present"] is True
    if phase_526_acceptance["status"] == "pending":
        assert phase_526_design["acceptance_state"] == "pending"
        assert phase_526_checklist["status"] == "implemented"
        assert phase_526_checklist["acceptance_state"] == "pending"
        assert phase_526_acceptance["acceptance_state"] == "pending"
        assert phase_526_acceptance["accepted_at"] is None
        assert phase_526_acceptance["parent_verification_completed"] is False
        assert phase_526_acceptance["controller_review_completed"] is False
    else:
        assert phase_526_acceptance["status"] == "accepted"
        assert phase_526_design["acceptance_state"] == "accepted"
        assert phase_526_checklist["status"] == "accepted"
        assert phase_526_checklist["acceptance_state"] == "accepted"
        assert phase_526_acceptance["acceptance_state"] == "accepted"
        assert phase_526_acceptance["accepted_at"] is not None
        assert phase_526_acceptance["parent_verification_completed"] is True
        assert phase_526_acceptance["controller_review_completed"] is True


def test_phase526_closeout_records_remain_accepted_with_canonical_status_history():
    phase_526_design = yaml.safe_load(
        PHASE_526_DESIGN.read_text(encoding="utf-8").split("---", 2)[1]
    )
    phase_526_checklist = yaml.safe_load(PHASE_526_CHECKLIST.read_text(encoding="utf-8"))
    phase_526_acceptance = yaml.safe_load(
        PHASE_526_ACCEPTANCE.read_text(encoding="utf-8").split("---", 2)[1]
    )
    status = next(
        line
        for line in ATTENTION_DOC.read_text(encoding="utf-8").splitlines()
        if re.match(r"^\s*-\s*Current status ", line)
    )

    assert phase_526_design["acceptance_state"] == "accepted"
    assert phase_526_checklist["status"] == "accepted"
    assert phase_526_checklist["acceptance_state"] == "accepted"
    assert phase_526_acceptance["acceptance_state"] == "accepted"
    assert phase_526_acceptance["status"] == "accepted"
    assert status.startswith(f"- {CURRENT_STATUS_PREFIX}")
    assert status.count(PHASE_526_STATUS_LABEL) == 1
    assert status.count(PHASE_527_STATUS_LABEL) == 1
    assert status.count(PHASE_528_STATUS_LABEL) == 1
    assert status.count(PHASE_529_STATUS_LABEL) == 1
    assert status.count(PHASE_530_STATUS_LABEL) == 1
    assert status.count(PHASE_531_STATUS_LABEL) == 1
    assert status.count(PHASE_532_STATUS_LABEL) == 1
    assert status.count(PHASE_533_STATUS_LABEL) == 1
    assert "Phase " + "534" not in status


def test_attention_current_status_line_is_current():
    lines = ATTENTION_DOC.read_text(encoding="utf-8").splitlines()

    status_lines = [line for line in lines if re.match(r"^\s*-\s*Current status ", line)]

    assert len(status_lines) == 1
    status = status_lines[0]
    other_header = "### 其他"
    adult_boundary = "- Adult-fiction non-negotiable boundaries defined in design doc §12.3 — do not build features that bypass provider safety systems."
    credentials_header = "### Hermes Tavern 凭证约束"
    status_index = lines.index(status)

    assert other_header in lines
    assert adult_boundary in lines
    assert credentials_header in lines
    assert lines.index(other_header) < lines.index(adult_boundary) < status_index
    assert status_index == lines.index(adult_boundary) + 1
    assert status_index < lines.index(credentials_header)

    assert status.startswith(f"- {CURRENT_STATUS_PREFIX}")
    phase_labels_status = status[len(f"- {CURRENT_STATUS_PREFIX}") :]
    assert len(REQUIRED_PHASE_LABELS) == 366
    phase_range = range(168, 534)
    assert [int(label.split()[1]) for label in REQUIRED_PHASE_LABELS] == list(range(168, 534))
    for label in REQUIRED_PHASE_LABELS:
        assert label in phase_labels_status
        assert phase_labels_status.count(label) == 1
    assert [phase_labels_status.index(label) for label in REQUIRED_PHASE_LABELS] == sorted(
        phase_labels_status.index(label) for label in REQUIRED_PHASE_LABELS
    )
    assert STALE_STATUS_PREFIX not in status
    assert PREVIOUS_STALE_STATUS_PREFIX not in status
    assert OLDER_STALE_STATUS_PREFIX not in status
    assert re.search(rf"(?<!\d){re.escape(STALE_PHASE_MARKER)}(?!\d)", status) is None
    assert re.search(rf"(?<!\d){re.escape(STALE_PHASE_MARKER_EN_DASH)}(?!\d)", status) is None
    assert re.search(rf"(?<!\d){re.escape(PREVIOUS_STALE_PHASE_MARKER)}(?!\d)", status) is None
    assert re.search(rf"(?<!\d){re.escape(PREVIOUS_STALE_PHASE_MARKER_EN_DASH)}(?!\d)", status) is None
    assert re.search(rf"(?<!\d){re.escape(OLDER_STALE_PHASE_MARKER)}(?!\d)", status) is None
    assert re.search(rf"(?<!\d){re.escape(OLDER_STALE_PHASE_MARKER_EN_DASH)}(?!\d)", status) is None
    assert re.search(rf"(?<!\d){re.escape(HISTORIC_STALE_PHASE_MARKER)}(?!\d)", status) is None
    assert re.search(rf"(?<!\d){re.escape(HISTORIC_STALE_PHASE_MARKER_EN_DASH)}(?!\d)", status) is None
    assert re.search(rf"(?<!\d){re.escape(OLDEST_STALE_PHASE_MARKER)}(?!\d)", status) is None
    assert re.search(rf"(?<!\d){re.escape(OLDEST_STALE_PHASE_MARKER_EN_DASH)}(?!\d)", status) is None
    assert re.search(rf"(?<!\d){re.escape(EARLIEST_STALE_PHASE_MARKER)}(?!\d)", status) is None
    assert re.search(rf"(?<!\d){re.escape(EARLIEST_STALE_PHASE_MARKER_EN_DASH)}(?!\d)", status) is None
    assert status.endswith(FINAL_STATUS_SUFFIX)
    aggregate_range = "range(168, 534)"
    stale_aggregate_range_533 = "".join(["range(168, ", "53", "3", ")"])
    assert all(f"Phase {phase} " in phase_labels_status for phase in phase_range)
    assert all(phase_labels_status.count(label) == 1 for label in REQUIRED_PHASE_LABELS)
    assert "Phase " + "534" not in status
    assert re.search(r"(?<!\d)Phase 121-167(?!\d)", status) is not None
    test = Path(__file__).read_text(encoding="utf-8")
    assert aggregate_range in test
    assert stale_aggregate_range_533 not in test
    assert re.findall(r"^CURRENT_STATUS_PREFIX\s*=", test, re.M) == ["CURRENT_STATUS_PREFIX ="]
    assert re.findall(r"^FINAL_STATUS_SUFFIX\s*=", test, re.M) == ["FINAL_STATUS_SUFFIX ="]
    assert CURRENT_STATUS_PREFIX in test
    assert all(label in test for label in REQUIRED_PHASE_LABELS)
    stale_aggregate_range_521 = "".join(["range(168, ", "52", "1", ")"])
    stale_aggregate_range_522 = "".join(["range(168, ", "52", "2", ")"])
    stale_aggregate_range_524 = "".join(["range(168, ", "52", "4", ")"])
    stale_aggregate_range_523 = "".join(["range(168, ", "52", "3", ")"])
    stale_aggregate_range_519 = "".join(["range(168, ", "51", "9", ")"])
    stale_aggregate_range_518 = "".join(["range(168, ", "51", "8", ")"])
    stale_aggregate_range_506 = "".join(["range(168, ", "50", "6", ")"])
    stale_aggregate_range_505 = "".join(["range(168, ", "50", "5", ")"])
    stale_aggregate_range_504 = "".join(["range(168, ", "50", "4", ")"])
    stale_aggregate_range_503 = "".join(["range(168, ", "50", "3", ")"])
    stale_aggregate_range_502 = "".join(["range(168, ", "50", "2", ")"])
    stale_aggregate_range_501 = "".join(["range(168, ", "50", "1", ")"])
    stale_aggregate_range_500 = "".join(["range(168, ", "50", "0", ")"])
    stale_aggregate_range_499 = "".join(["range(168, ", "49", "9", ")"])
    stale_aggregate_range_498 = "".join(["range(168, ", "49", "8", ")"])
    stale_aggregate_range_497 = "".join(["range(168, ", "49", "7", ")"])
    stale_aggregate_range_496 = "".join(["range(168, ", "49", "6", ")"])
    stale_aggregate_range_351 = "".join(["range(168, ", "35", "1", ")"])
    stale_aggregate_range_352 = "".join(["range(168, ", "35", "2", ")"])
    stale_aggregate_range_353 = "".join(["range(168, ", "35", "3", ")"])
    stale_aggregate_range_354 = "".join(["range(168, ", "35", "4", ")"])
    stale_aggregate_range_355 = "".join(["range(168, ", "35", "5", ")"])
    stale_aggregate_range_356 = "".join(["range(168, ", "35", "6", ")"])
    stale_aggregate_range_357 = "".join(["range(168, ", "35", "7", ")"])
    stale_aggregate_range_358 = "".join(["range(168, ", "35", "8", ")"])
    stale_aggregate_range_359 = "".join(["range(168, ", "35", "9", ")"])
    stale_aggregate_range_360 = "".join(["range(168, ", "36", "0", ")"])
    stale_aggregate_range_361 = "".join(["range(168, ", "36", "1", ")"])
    stale_aggregate_range_366 = "".join(["range(168, ", "36", "6", ")"])
    stale_aggregate_range_367 = "".join(["range(168, ", "36", "7", ")"])
    stale_aggregate_range_369 = "".join(["range(168, ", "36", "9", ")"])
    stale_aggregate_range_370 = "".join(["range(168, ", "37", "0", ")"])
    stale_aggregate_range_371 = "".join(["range(168, ", "37", "1", ")"])
    stale_aggregate_range_372 = "".join(["range(168, ", "37", "2", ")"])
    stale_aggregate_range_373 = "".join(["range(168, ", "37", "3", ")"])
    stale_aggregate_range_374 = "".join(["range(168, ", "37", "4", ")"])
    stale_aggregate_range_375 = "".join(["range(168, ", "37", "5", ")"])
    stale_aggregate_range_368 = "".join(["range(168, ", "36", "8", ")"])
    stale_aggregate_range_365 = "".join(["range(168, ", "36", "5", ")"])
    stale_aggregate_range_364 = "".join(["range(168, ", "36", "4", ")"])
    stale_aggregate_range_363 = "".join(["range(168, ", "36", "3", ")"])
    stale_aggregate_range_362 = "".join(["range(168, ", "36", "2", ")"])
    stale_aggregate_range_376 = "".join(["range(168, ", "37", "6", ")"])
    stale_aggregate_range_377 = "".join(["range(168, ", "37", "7", ")"])
    stale_aggregate_range_378 = "".join(["range(168, ", "37", "8", ")"])
    stale_aggregate_range_379 = "".join(["range(168, ", "37", "9", ")"])
    stale_aggregate_range_380 = "".join(["range(168, ", "38", "0", ")"])
    stale_aggregate_range_381 = "".join(["range(168, ", "38", "1", ")"])
    stale_aggregate_range_382 = "".join(["range(168, ", "38", "2", ")"])
    stale_aggregate_range_383 = "".join(["range(168, ", "38", "3", ")"])
    stale_aggregate_range_384 = "".join(["range(168, ", "38", "4", ")"])
    stale_aggregate_range_385 = "".join(["range(168, ", "38", "5", ")"])
    stale_aggregate_range_386 = "".join(["range(168, ", "38", "6", ")"])
    stale_aggregate_range_387 = "".join(["range(168, ", "38", "7", ")"])
    stale_aggregate_range_388 = "".join(["range(168, ", "38", "8", ")"])
    stale_aggregate_range_389 = "".join(["range(168, ", "38", "9", ")"])
    stale_aggregate_range_390 = "".join(["range(168, ", "39", "0", ")"])
    stale_aggregate_range_391 = "".join(["range(168, ", "39", "1", ")"])
    stale_aggregate_range_392 = "".join(["range(168, ", "39", "2", ")"])
    stale_aggregate_range_393 = "".join(["range(168, ", "39", "3", ")"])
    stale_aggregate_range_394 = "".join(["range(168, ", "39", "4", ")"])
    stale_aggregate_range_395 = "".join(["range(168, ", "39", "5", ")"])
    stale_aggregate_range_396 = "".join(["range(168, ", "39", "6", ")"])
    stale_aggregate_range_397 = "".join(["range(168, ", "39", "7", ")"])
    stale_aggregate_range_398 = "".join(["range(168, ", "39", "8", ")"])
    stale_aggregate_range_399 = "".join(["range(168, ", "39", "9", ")"])
    stale_aggregate_range_400 = "".join(["range(168, ", "40", "0", ")"])
    stale_aggregate_range_401 = "".join(["range(168, ", "40", "1", ")"])
    stale_aggregate_range_402 = "".join(["range(168, ", "40", "2", ")"])
    stale_aggregate_range_403 = "".join(["range(168, ", "40", "3", ")"])
    stale_aggregate_range_404 = "".join(["range(168, ", "40", "4", ")"])
    stale_aggregate_range_405 = "".join(["range(168, ", "40", "5", ")"])
    stale_aggregate_range_406 = "".join(["range(168, ", "40", "6", ")"])
    stale_aggregate_range_407 = "".join(["range(168, ", "40", "7", ")"])
    stale_aggregate_range_408 = "".join(["range(168, ", "40", "8", ")"])
    stale_aggregate_range_409 = "".join(["range(168, ", "40", "9", ")"])
    stale_aggregate_range_410 = "".join(["range(168, ", "41", "0", ")"])
    stale_aggregate_range_411 = "".join(["range(168, ", "41", "1", ")"])
    stale_aggregate_range_412 = "".join(["range(168, ", "41", "2", ")"])
    stale_aggregate_range_413 = "".join(["range(168, ", "41", "3", ")"])
    stale_aggregate_range_414 = "".join(["range(168, ", "41", "4", ")"])
    stale_aggregate_range_415 = "".join(["range(168, ", "41", "5", ")"])
    stale_aggregate_range_416 = "".join(["range(168, ", "41", "6", ")"])
    stale_aggregate_range_417 = "".join(["range(168, ", "41", "7", ")"])
    stale_aggregate_range_418 = "".join(["range(168, ", "41", "8", ")"])
    stale_aggregate_range_419 = "".join(["range(168, ", "41", "9", ")"])
    stale_aggregate_range_420 = "".join(["range(168, ", "42", "0", ")"])
    stale_aggregate_range_421 = "".join(["range(168, ", "42", "1", ")"])
    stale_aggregate_range_422 = "".join(["range(168, ", "42", "2", ")"])
    stale_aggregate_range_423 = "".join(["range(168, ", "42", "3", ")"])
    stale_aggregate_range_424 = "".join(["range(168, ", "42", "4", ")"])
    stale_aggregate_range_425 = "".join(["range(168, ", "42", "5", ")"])
    stale_aggregate_range_426 = "".join(["range(168, ", "42", "6", ")"])
    stale_aggregate_range_427 = "".join(["range(168, ", "42", "7", ")"])
    stale_aggregate_range_428 = "".join(["range(168, ", "42", "8", ")"])
    stale_aggregate_range_429 = "".join(["range(168, ", "42", "9", ")"])
    stale_aggregate_range_430 = "".join(["range(168, ", "43", "0", ")"])
    stale_aggregate_range_431 = "".join(["range(168, ", "43", "1", ")"])
    stale_aggregate_range_432 = "".join(["range(168, ", "43", "2", ")"])
    stale_aggregate_range_433 = "".join(["range(168, ", "43", "3", ")"])
    stale_aggregate_range_434 = "".join(["range(168, ", "43", "4", ")"])
    stale_aggregate_range_435 = "".join(["range(168, ", "43", "5", ")"])
    stale_aggregate_range_436 = "".join(["range(168, ", "43", "6", ")"])
    stale_aggregate_range_437 = "".join(["range(168, ", "43", "7", ")"])
    stale_aggregate_range_438 = "".join(["range(168, ", "43", "8", ")"])
    stale_aggregate_range_439 = "".join(["range(168, ", "43", "9", ")"])
    stale_aggregate_range_440 = "".join(["range(168, ", "44", "0", ")"])
    stale_aggregate_range_441 = "".join(["range(168, ", "44", "1", ")"])
    stale_aggregate_range_442 = "".join(["range(168, ", "44", "2", ")"])
    stale_aggregate_range_443 = "".join(["range(168, ", "44", "3", ")"])
    stale_aggregate_range_444 = "".join(["range(168, ", "44", "4", ")"])
    stale_aggregate_range_445 = "".join(["range(168, ", "44", "5", ")"])
    stale_aggregate_range_446 = "".join(["range(168, ", "44", "6", ")"])
    stale_aggregate_range_447 = "".join(["range(168, ", "44", "7", ")"])
    stale_aggregate_range_448 = "".join(["range(168, ", "44", "8", ")"])
    stale_aggregate_range_449 = "".join(["range(168, ", "44", "9", ")"])
    stale_aggregate_range_450 = "".join(["range(168, ", "45", "0", ")"])
    stale_aggregate_range_451 = "".join(["range(168, ", "45", "1", ")"])
    stale_aggregate_range_452 = "".join(["range(168, ", "45", "2", ")"])
    stale_aggregate_range_453 = "".join(["range(168, ", "45", "3", ")"])
    stale_aggregate_range_454 = "".join(["range(168, ", "45", "4", ")"])
    stale_aggregate_range_455 = "".join(["range(168, ", "45", "5", ")"])
    stale_aggregate_range_456 = "".join(["range(168, ", "45", "6", ")"])
    stale_aggregate_range_457 = "".join(["range(168, ", "45", "7", ")"])
    stale_aggregate_range_458 = "".join(["range(168, ", "45", "8", ")"])
    stale_aggregate_range_459 = "".join(["range(168, ", "45", "9", ")"])
    stale_aggregate_range_460 = "".join(["range(168, ", "46", "0", ")"])
    stale_aggregate_range_461 = "".join(["range(168, ", "46", "1", ")"])
    stale_aggregate_range_462 = "".join(["range(168, ", "46", "2", ")"])
    stale_aggregate_range_463 = "".join(["range(168, ", "46", "3", ")"])
    stale_aggregate_range_464 = "".join(["range(168, ", "46", "4", ")"])
    stale_aggregate_range_465 = "".join(["range(168, ", "46", "5", ")"])
    stale_aggregate_range_466 = "".join(["range(168, ", "46", "6", ")"])
    stale_aggregate_range_467 = "".join(["range(168, ", "46", "7", ")"])
    stale_aggregate_range_468 = "".join(["range(168, ", "46", "8", ")"])
    stale_aggregate_range_469 = "".join(["range(168, ", "46", "9", ")"])
    stale_aggregate_range_470 = "".join(["range(168, ", "47", "0", ")"])
    stale_aggregate_range_471 = "".join(["range(168, ", "47", "1", ")"])
    stale_aggregate_range_472 = "".join(["range(168, ", "47", "2", ")"])
    stale_aggregate_range_473 = "".join(["range(168, ", "47", "3", ")"])
    stale_aggregate_range_474 = "".join(["range(168, ", "47", "4", ")"])
    stale_aggregate_range_475 = "".join(["range(168, ", "47", "5", ")"])
    stale_aggregate_range_476 = "".join(["range(168, ", "47", "6", ")"])
    stale_aggregate_range_477 = "".join(["range(168, ", "47", "7", ")"])
    stale_aggregate_range_478 = "".join(["range(168, ", "47", "8", ")"])
    stale_aggregate_range_479 = "".join(["range(168, ", "47", "9", ")"])
    stale_aggregate_range_480 = "".join(["range(168, ", "48", "0", ")"])
    stale_aggregate_range_481 = "".join(["range(168, ", "48", "1", ")"])
    stale_aggregate_range_482 = "".join(["range(168, ", "48", "2", ")"])
    stale_aggregate_range_483 = "".join(["range(168, ", "48", "3", ")"])
    stale_aggregate_range_486 = "".join(["range(168, ", "48", "6", ")"])
    stale_aggregate_range_487 = "".join(["range(168, ", "48", "7", ")"])
    stale_aggregate_range_485 = "".join(["range(168, ", "48", "5", ")"])
    stale_aggregate_range_484 = "".join(["range(168, ", "48", "4", ")"])
    stale_aggregate_range_349 = "".join(["range(168, ", "34", "9", ")"])
    stale_aggregate_range_350 = "".join(["range(168, ", "35", "0", ")"])
    stale_aggregate_range_348 = "".join(["range(168, ", "34", "8", ")"])
    stale_aggregate_range_347 = "".join(["range(168, ", "34", "7", ")"])
    stale_aggregate_range_341 = "".join(["range(168, ", "34", "1", ")"])
    stale_aggregate_range_342 = "".join(["range(168, ", "34", "2", ")"])
    stale_aggregate_range_343 = "".join(["range(168, ", "34", "3", ")"])
    stale_aggregate_range_344 = "".join(["range(168, ", "34", "4", ")"])
    stale_aggregate_range_345 = "".join(["range(168, ", "34", "5", ")"])
    stale_aggregate_range_346 = "".join(["range(168, ", "34", "6", ")"])
    stale_aggregate_range_340 = "".join(["range(168, ", "34", "0", ")"])
    stale_aggregate_range_339 = "".join(["range(168, ", "33", "9", ")"])
    stale_aggregate_range_338 = "".join(["range(168, ", "33", "8", ")"])
    stale_aggregate_range_329 = "".join(["range(168, ", "32", "9", ")"])
    stale_aggregate_range_330 = "".join(["range(168, ", "33", "0", ")"])
    stale_aggregate_range_331 = "".join(["range(168, ", "33", "1", ")"])
    stale_aggregate_range_332 = "".join(["range(168, ", "33", "2", ")"])
    stale_aggregate_range_333 = "".join(["range(168, ", "33", "3", ")"])
    stale_aggregate_range_334 = "".join(["range(168, ", "33", "4", ")"])
    stale_aggregate_range_335 = "".join(["range(168, ", "33", "5", ")"])
    stale_aggregate_range_336 = "".join(["range(168, ", "33", "6", ")"])
    stale_aggregate_range_337 = "".join(["range(168, ", "33", "7", ")"])
    stale_aggregate_range_327 = "".join(["range(168, ", "32", "7", ")"])
    stale_aggregate_range_328 = "".join(["range(168, ", "32", "8", ")"])
    stale_aggregate_range_326 = "".join(["range(168, ", "32", "6", ")"])
    stale_aggregate_range_324 = "".join(["range(168, ", "32", "4", ")"])
    stale_aggregate_range_325 = "".join(["range(168, ", "32", "5", ")"])
    stale_aggregate_range_322 = "".join(["range(168, ", "32", "2", ")"])
    stale_aggregate_range_323 = "".join(["range(168, ", "32", "3", ")"])
    stale_aggregate_range_311 = "".join(["range(168, ", "31", "1", ")"])
    stale_aggregate_range_313 = "".join(["range(168, ", "31", "3", ")"])
    stale_aggregate_range_321 = "".join(["range(168, ", "32", "1", ")"])
    stale_aggregate_range_320 = "".join(["range(168, ", "32", "0", ")"])
    stale_aggregate_range_318 = "".join(["range(168, ", "31", "8", ")"])
    stale_aggregate_range_319 = "".join(["range(168, ", "31", "9", ")"])
    stale_aggregate_range_317 = "".join(["range(168, ", "31", "7", ")"])
    stale_aggregate_range_316 = "".join(["range(168, ", "31", "6", ")"])
    stale_aggregate_range_315 = "".join(["range(168, ", "31", "5", ")"])
    stale_aggregate_range_314 = "".join(["range(168, ", "31", "4", ")"])
    stale_aggregate_range_312 = "".join(["range(168, ", "31", "2", ")"])
    stale_aggregate_range_310 = "".join(["range(168, ", "31", "0", ")"])
    stale_aggregate_range_309 = "".join(["range(168, ", "30", "9", ")"])
    stale_aggregate_range_308 = "".join(["range(168, ", "30", "8", ")"])
    stale_aggregate_range_306 = "".join(["range(168, ", "30", "6", ")"])
    stale_aggregate_range_307 = "".join(["range(168, ", "30", "7", ")"])
    stale_aggregate_range_305 = "".join(["range(168, ", "30", "5", ")"])
    stale_aggregate_range_303 = "".join(["range(168, ", "30", "3", ")"])
    stale_aggregate_range_302 = "".join(["range(168, ", "30", "2", ")"])
    stale_aggregate_range_300 = "".join(["range(168, ", "30", "0", ")"])
    stale_aggregate_range_301 = "".join(["range(168, ", "30", "1", ")"])
    stale_aggregate_range_304 = "".join(["range(168, ", "30", "4", ")"])
    stale_aggregate_range_297 = "".join(["range(168, ", "29", "7", ")"])
    stale_aggregate_range_299 = "".join(["range(168, ", "29", "9", ")"])
    stale_aggregate_range_298 = "".join(["range(168, ", "29", "8", ")"])
    stale_aggregate_range_296 = "".join(["range(168, ", "29", "6", ")"])
    stale_aggregate_range_295 = "".join(["range(168, ", "29", "5", ")"])
    stale_aggregate_range_294 = "".join(["range(168, ", "29", "4", ")"])
    stale_aggregate_range_293 = "".join(["range(168, ", "29", "3", ")"])
    stale_aggregate_range_292 = "".join(["range(168, ", "29", "2", ")"])
    stale_aggregate_range_291 = "".join(["range(168, ", "29", "1", ")"])
    stale_aggregate_range_290 = "".join(["range(168, ", "29", "0", ")"])
    stale_aggregate_range_289 = "".join(["range(168, ", "28", "9", ")"])
    stale_aggregate_range_288 = "".join(["range(168, ", "28", "8", ")"])
    stale_aggregate_range_287 = "".join(["range(168, ", "28", "7", ")"])
    stale_aggregate_range_286 = "".join(["range(168, ", "28", "6", ")"])
    stale_aggregate_range_285 = "".join(["range(168, ", "28", "5", ")"])
    stale_aggregate_range_284 = "".join(["range(168, ", "28", "4", ")"])
    stale_aggregate_range_283 = "".join(["range(168, ", "28", "3", ")"])
    stale_aggregate_range_282 = "".join(["range(168, ", "28", "2", ")"])
    stale_aggregate_range_281 = "".join(["range(168, ", "28", "1", ")"])
    for stale_range in (
        stale_aggregate_range_521,
        stale_aggregate_range_522,
        stale_aggregate_range_524,
        stale_aggregate_range_523,
        stale_aggregate_range_519,
        stale_aggregate_range_518,
        stale_aggregate_range_506,
        stale_aggregate_range_503,
        stale_aggregate_range_502,
        stale_aggregate_range_501,
        stale_aggregate_range_500,
        stale_aggregate_range_499,
        stale_aggregate_range_498,
        stale_aggregate_range_497,
        stale_aggregate_range_496,
        stale_aggregate_range_372,
        stale_aggregate_range_367,
        stale_aggregate_range_368,
        stale_aggregate_range_369,
        stale_aggregate_range_370,
        stale_aggregate_range_371,
        stale_aggregate_range_366,
        stale_aggregate_range_365,
        stale_aggregate_range_364,
        stale_aggregate_range_363,
        stale_aggregate_range_355,
        stale_aggregate_range_356,
        stale_aggregate_range_357,
        stale_aggregate_range_360,
        stale_aggregate_range_361,
        stale_aggregate_range_362,
        stale_aggregate_range_359,
        stale_aggregate_range_358,
        stale_aggregate_range_374,
        stale_aggregate_range_353,
        stale_aggregate_range_351,
        stale_aggregate_range_352,
        stale_aggregate_range_350,
        stale_aggregate_range_349,
        stale_aggregate_range_348,
        stale_aggregate_range_347,
        stale_aggregate_range_341,
        stale_aggregate_range_340,
        stale_aggregate_range_339,
        stale_aggregate_range_337,
        stale_aggregate_range_346,
        stale_aggregate_range_345,
        stale_aggregate_range_343,
        stale_aggregate_range_344,
        stale_aggregate_range_342,
        stale_aggregate_range_338,
        stale_aggregate_range_333,
        stale_aggregate_range_336,
        stale_aggregate_range_335,
        stale_aggregate_range_354,
        stale_aggregate_range_334,
        stale_aggregate_range_331,
        stale_aggregate_range_329,
        stale_aggregate_range_330,
        stale_aggregate_range_328,
        stale_aggregate_range_327,
        stale_aggregate_range_326,
        stale_aggregate_range_324,
        stale_aggregate_range_325,
        stale_aggregate_range_323,
        stale_aggregate_range_322,
        stale_aggregate_range_321,
        stale_aggregate_range_320,
        stale_aggregate_range_318,
        stale_aggregate_range_317,
        stale_aggregate_range_319,
        stale_aggregate_range_316,
        stale_aggregate_range_315,
        stale_aggregate_range_314,
        stale_aggregate_range_313,
        stale_aggregate_range_312,
        stale_aggregate_range_311,
        stale_aggregate_range_310,
        stale_aggregate_range_309,
        stale_aggregate_range_308,
        stale_aggregate_range_307,
        stale_aggregate_range_306,
        stale_aggregate_range_305,
        stale_aggregate_range_304,
        stale_aggregate_range_303,
        stale_aggregate_range_302,
        stale_aggregate_range_301,
        stale_aggregate_range_300,
        stale_aggregate_range_299,
        stale_aggregate_range_298,
        stale_aggregate_range_297,
        stale_aggregate_range_296,
        stale_aggregate_range_295,
        stale_aggregate_range_294,
        stale_aggregate_range_293,
        stale_aggregate_range_292,
        stale_aggregate_range_291,
        stale_aggregate_range_290,
        stale_aggregate_range_289,
        stale_aggregate_range_288,
        stale_aggregate_range_287,
        stale_aggregate_range_286,
        stale_aggregate_range_285,
        stale_aggregate_range_284,
        stale_aggregate_range_283,
        stale_aggregate_range_282,
        stale_aggregate_range_281,
        stale_aggregate_range_375,
        stale_aggregate_range_373,
        stale_aggregate_range_377,
        stale_aggregate_range_378,
        stale_aggregate_range_379,
        stale_aggregate_range_380,
        stale_aggregate_range_381,
        stale_aggregate_range_382,
        stale_aggregate_range_383,
        stale_aggregate_range_384,
        stale_aggregate_range_385,
        stale_aggregate_range_386,
        stale_aggregate_range_387,
        stale_aggregate_range_388,
        stale_aggregate_range_389,
        stale_aggregate_range_390,
        stale_aggregate_range_391,
        stale_aggregate_range_392,
        stale_aggregate_range_393,
        stale_aggregate_range_394,
        stale_aggregate_range_395,
        stale_aggregate_range_396,
        stale_aggregate_range_397,
        stale_aggregate_range_398,
        stale_aggregate_range_399,
        stale_aggregate_range_400,
        stale_aggregate_range_401,
        stale_aggregate_range_402,
        stale_aggregate_range_403,
        stale_aggregate_range_404,
        stale_aggregate_range_405,
        stale_aggregate_range_406,
        stale_aggregate_range_407,
        stale_aggregate_range_408,
        stale_aggregate_range_409,
        stale_aggregate_range_410,
        stale_aggregate_range_411,
        stale_aggregate_range_412,
        stale_aggregate_range_413,
        stale_aggregate_range_414,
        stale_aggregate_range_415,
        stale_aggregate_range_416,
        stale_aggregate_range_417,
        stale_aggregate_range_418,
        stale_aggregate_range_419,
        stale_aggregate_range_420,
        stale_aggregate_range_421,
        stale_aggregate_range_422,
        stale_aggregate_range_423,
        stale_aggregate_range_424,
        stale_aggregate_range_425,
        stale_aggregate_range_426,
        stale_aggregate_range_427,
        stale_aggregate_range_428,
        stale_aggregate_range_505,
        stale_aggregate_range_504,
        stale_aggregate_range_429,
        stale_aggregate_range_430,
        stale_aggregate_range_431,
        stale_aggregate_range_432,
        stale_aggregate_range_433,
        stale_aggregate_range_434,
        stale_aggregate_range_435,
        stale_aggregate_range_436,
        stale_aggregate_range_437,
        stale_aggregate_range_438,
        stale_aggregate_range_439,
        stale_aggregate_range_440,
        stale_aggregate_range_441,
        stale_aggregate_range_442,
        stale_aggregate_range_443,
        stale_aggregate_range_444,
        stale_aggregate_range_445,
        stale_aggregate_range_446,
        stale_aggregate_range_447,
        stale_aggregate_range_448,
        stale_aggregate_range_449,
        stale_aggregate_range_450,
        stale_aggregate_range_451,
        stale_aggregate_range_452,
        stale_aggregate_range_453,
        stale_aggregate_range_454,
        stale_aggregate_range_455,
        stale_aggregate_range_456,
        stale_aggregate_range_457,
        stale_aggregate_range_458,
        stale_aggregate_range_459,
        stale_aggregate_range_460,
        stale_aggregate_range_462,
        stale_aggregate_range_461,
        stale_aggregate_range_463,
        stale_aggregate_range_464,
        stale_aggregate_range_465,
        stale_aggregate_range_466,
        stale_aggregate_range_467,
        stale_aggregate_range_468,
        stale_aggregate_range_469,
        stale_aggregate_range_470,
        stale_aggregate_range_471,
        stale_aggregate_range_472,
        stale_aggregate_range_473,
        stale_aggregate_range_475,
        stale_aggregate_range_476,
        stale_aggregate_range_477,
        stale_aggregate_range_478,
        stale_aggregate_range_479,
        stale_aggregate_range_480,
        stale_aggregate_range_483,
        stale_aggregate_range_484,
        stale_aggregate_range_485,
        stale_aggregate_range_486,
        stale_aggregate_range_487,
        stale_aggregate_range_482,
        stale_aggregate_range_481,
        stale_aggregate_range_474,
        stale_aggregate_range_376,
    ):
        assert stale_range not in test
    stale_aggregate_guard_521 = "".join(["range(168, ", "52", str(1), ")"])
    stale_aggregate_guard_518 = "".join(["range(168, ", "51", str(8), ")"])
    stale_aggregate_guard_510 = "".join(["range(168, ", "51", str(0), ")"])
    stale_aggregate_guard_509 = "".join(["range(168, ", "50", str(9), ")"])
    stale_aggregate_guard_508 = "".join(["range(168, ", "50", str(8), ")"])
    stale_aggregate_guard_507 = "".join(["range(168, ", "50", str(7), ")"])
    stale_aggregate_guard_506 = "".join(["range(168, ", "50", str(6), ")"])
    stale_aggregate_guard_505 = "".join(["range(168, ", "50", str(5), ")"])
    stale_aggregate_guard_504 = "".join(["range(168, ", "50", str(4), ")"])
    stale_aggregate_guard_503 = "".join(["range(168, ", "50", str(3), ")"])
    stale_aggregate_guard_502 = "".join(["range(168, ", "50", str(2), ")"])
    stale_aggregate_guard_501 = "".join(["range(168, ", "50", str(1), ")"])
    stale_aggregate_guard_500 = "".join(["range(168, ", "50", str(0), ")"])
    stale_aggregate_guard_499 = "".join(["range(168, ", "49", str(9), ")"])
    stale_aggregate_guard_498 = "".join(["range(168, ", "49", str(8), ")"])
    stale_aggregate_guard_497 = "".join(["range(168, ", "49", str(7), ")"])
    stale_aggregate_guard_496 = "".join(["range(168, ", "49", str(6), ")"])
    stale_aggregate_guard_488 = "".join(["range(168, ", "48", str(8), ")"])
    stale_aggregate_guard_490 = "".join(["range(168, ", "49", str(0), ")"])
    stale_aggregate_guard_491 = "".join(["range(168, ", "49", str(1), ")"])
    stale_aggregate_guard_492 = "".join(["range(168, ", "49", str(2), ")"])
    stale_aggregate_guard_493 = "".join(["range(168, ", "49", str(3), ")"])
    stale_aggregate_guard_494 = "".join(["range(168, ", "49", str(4), ")"])
    stale_aggregate_guard_495 = "".join(["range(168, ", "49", str(5), ")"])
    stale_aggregate_guard_489 = "".join(["range(168, ", "48", str(9), ")"])
    stale_aggregate_guard_480 = "".join(["range(168, ", "48", str(0), ")"])
    stale_aggregate_guard_481 = "".join(["range(168, ", "48", str(1), ")"])
    stale_aggregate_guard_482 = "".join(["range(168, ", "48", str(2), ")"])
    stale_aggregate_guard_483 = "".join(["range(168, ", "48", str(3), ")"])
    stale_aggregate_guard_486 = "".join(["range(168, ", "48", str(6), ")"])
    stale_aggregate_guard_487 = "".join(["range(168, ", "48", str(7), ")"])
    stale_aggregate_guard_485 = "".join(["range(168, ", "48", str(5), ")"])
    stale_aggregate_guard_484 = "".join(["range(168, ", "48", str(4), ")"])
    stale_aggregate_guard_470 = "".join(["range(168, ", "47", str(0), ")"])
    stale_aggregate_guard_471 = "".join(["range(168, ", "47", str(1), ")"])
    stale_aggregate_guard_472 = "".join(["range(168, ", "47", str(2), ")"])
    stale_aggregate_guard_473 = "".join(["range(168, ", "47", str(3), ")"])
    stale_aggregate_guard_474 = "".join(["range(168, ", "47", str(4), ")"])
    stale_aggregate_guard_475 = "".join(["range(168, ", "47", str(5), ")"])
    stale_aggregate_guard_476 = "".join(["range(168, ", "47", str(6), ")"])
    stale_aggregate_guard_477 = "".join(["range(168, ", "47", str(7), ")"])
    stale_aggregate_guard_478 = "".join(["range(168, ", "47", str(8), ")"])
    stale_aggregate_guard_479 = "".join(["range(168, ", "47", str(9), ")"])
    stale_aggregate_guard_469 = "".join(["range(168, ", "46", str(9), ")"])
    stale_aggregate_guard_468 = "".join(["range(168, ", "46", str(8), ")"])
    stale_aggregate_guard_467 = "".join(["range(168, ", "46", str(7), ")"])
    stale_aggregate_guard_466 = "".join(["range(168, ", "46", str(6), ")"])
    stale_aggregate_guard_465 = "".join(["range(168, ", "46", str(5), ")"])
    stale_aggregate_guard_464 = "".join(["range(168, ", "46", str(4), ")"])
    stale_aggregate_guard_463 = "".join(["range(168, ", "46", str(3), ")"])
    stale_aggregate_guard_462 = "".join(["range(168, ", "46", str(2), ")"])
    stale_aggregate_guard_461 = "".join(["range(168, ", "46", str(1), ")"])
    stale_aggregate_guard_460 = "".join(["range(168, ", "46", str(0), ")"])
    stale_aggregate_guard_459 = "".join(["range(168, ", "45", str(9), ")"])
    stale_aggregate_guard_458 = "".join(["range(168, ", "45", str(8), ")"])
    stale_aggregate_guard_457 = "".join(["range(168, ", "45", str(7), ")"])
    stale_aggregate_guard_456 = "".join(["range(168, ", "45", str(6), ")"])
    stale_aggregate_guard_455 = "".join(["range(168, ", "45", str(5), ")"])
    stale_aggregate_guard_454 = "".join(["range(168, ", "45", str(4), ")"])
    stale_aggregate_guard_453 = "".join(["range(168, ", "45", str(3), ")"])
    stale_aggregate_guard_452 = "".join(["range(168, ", "45", str(2), ")"])
    stale_aggregate_guard_451 = "".join(["range(168, ", "45", str(1), ")"])
    stale_aggregate_guard_450 = "".join(["range(168, ", "45", str(0), ")"])
    stale_aggregate_guard_449 = "".join(["range(168, ", "44", str(9), ")"])
    stale_aggregate_guard_448 = "".join(["range(168, ", "44", str(8), ")"])
    stale_aggregate_guard_447 = "".join(["range(168, ", "44", str(7), ")"])
    stale_aggregate_guard_446 = "".join(["range(168, ", "44", str(6), ")"])
    stale_aggregate_guard_445 = "".join(["range(168, ", "44", str(5), ")"])
    stale_aggregate_guard_444 = "".join(["range(168, ", "44", str(4), ")"])
    stale_aggregate_guard_443 = "".join(["range(168, ", "44", str(3), ")"])
    stale_aggregate_guard_442 = "".join(["range(168, ", "44", str(2), ")"])
    stale_aggregate_guard_441 = "".join(["range(168, ", "44", str(1), ")"])
    stale_aggregate_guard_440 = "".join(["range(168, ", "44", str(0), ")"])
    stale_aggregate_guard_439 = "".join(["range(168, ", "43", str(9), ")"])
    stale_aggregate_guard_438 = "".join(["range(168, ", "43", str(8), ")"])
    stale_aggregate_guard_437 = "".join(["range(168, ", "43", str(7), ")"])
    stale_aggregate_guard_436 = "".join(["range(168, ", "43", str(6), ")"])
    stale_aggregate_guard_435 = "".join(["range(168, ", "43", str(5), ")"])
    stale_aggregate_guard_434 = "".join(["range(168, ", "43", str(4), ")"])
    stale_aggregate_guard_433 = "".join(["range(168, ", "43", str(3), ")"])
    stale_aggregate_guard_432 = "".join(["range(168, ", "43", str(2), ")"])
    stale_aggregate_guard_431 = "".join(["range(168, ", "43", str(1), ")"])
    stale_aggregate_guard_430 = "".join(["range(168, ", "43", str(0), ")"])
    stale_aggregate_guard_429 = "".join(["range(168, ", "42", str(9), ")"])
    stale_aggregate_guard_428 = "".join(["range(168, ", "42", str(8), ")"])
    stale_aggregate_guard_426 = "".join(["range(168, ", "42", str(6), ")"])
    stale_aggregate_guard_427 = "".join(["range(168, ", "42", str(7), ")"])
    stale_aggregate_guard_425 = "".join(["range(168, ", "42", str(5), ")"])
    stale_aggregate_guard_421 = "".join(["range(168, ", "42", str(1), ")"])
    stale_aggregate_guard_422 = "".join(["range(168, ", "42", str(2), ")"])
    stale_aggregate_guard_423 = "".join(["range(168, ", "42", str(3), ")"])
    stale_aggregate_guard_424 = "".join(["range(168, ", "42", str(4), ")"])
    assert stale_aggregate_guard_521 not in test
    assert stale_aggregate_guard_518 not in test
    assert stale_aggregate_guard_510 not in test
    assert stale_aggregate_guard_509 not in test
    assert stale_aggregate_guard_508 not in test
    assert stale_aggregate_guard_507 not in test
    assert stale_aggregate_guard_506 not in test
    assert stale_aggregate_guard_505 not in test
    assert stale_aggregate_guard_504 not in test
    assert stale_aggregate_guard_503 not in test
    assert stale_aggregate_guard_502 not in test
    assert stale_aggregate_guard_501 not in test
    assert stale_aggregate_guard_500 not in test
    assert stale_aggregate_guard_499 not in test
    assert stale_aggregate_guard_498 not in test
    assert stale_aggregate_guard_497 not in test
    assert stale_aggregate_guard_496 not in test
    assert stale_aggregate_guard_492 not in test
    assert stale_aggregate_guard_493 not in test
    assert stale_aggregate_guard_494 not in test
    assert stale_aggregate_guard_495 not in test
    assert stale_aggregate_guard_491 not in test
    assert stale_aggregate_guard_490 not in test
    assert stale_aggregate_guard_489 not in test
    assert stale_aggregate_guard_488 not in test
    assert stale_aggregate_guard_487 not in test
    assert stale_aggregate_guard_486 not in test
    assert stale_aggregate_guard_485 not in test
    assert stale_aggregate_guard_484 not in test
    assert stale_aggregate_guard_483 not in test
    assert stale_aggregate_guard_482 not in test
    assert stale_aggregate_guard_481 not in test
    assert stale_aggregate_guard_480 not in test
    assert stale_aggregate_guard_479 not in test
    assert stale_aggregate_guard_478 not in test
    assert stale_aggregate_guard_477 not in test
    assert stale_aggregate_guard_476 not in test
    assert stale_aggregate_guard_475 not in test
    assert stale_aggregate_guard_474 not in test
    assert stale_aggregate_guard_473 not in test
    assert stale_aggregate_guard_472 not in test
    assert stale_aggregate_guard_471 not in test
    assert stale_aggregate_guard_470 not in test
    assert stale_aggregate_guard_469 not in test
    assert stale_aggregate_guard_468 not in test
    assert stale_aggregate_guard_467 not in test
    assert stale_aggregate_guard_466 not in test
    assert stale_aggregate_guard_465 not in test
    assert stale_aggregate_guard_464 not in test
    assert stale_aggregate_guard_463 not in test
    assert stale_aggregate_guard_462 not in test
    assert stale_aggregate_guard_461 not in test
    assert stale_aggregate_guard_460 not in test
    assert stale_aggregate_guard_459 not in test
    assert stale_aggregate_guard_458 not in test
    assert stale_aggregate_guard_457 not in test
    assert stale_aggregate_guard_456 not in test
    assert stale_aggregate_guard_455 not in test
    assert stale_aggregate_guard_454 not in test
    assert stale_aggregate_guard_453 not in test
    assert stale_aggregate_guard_452 not in test
    assert stale_aggregate_guard_451 not in test
    assert stale_aggregate_guard_450 not in test
    assert stale_aggregate_guard_449 not in test
    assert stale_aggregate_guard_448 not in test
    assert stale_aggregate_guard_447 not in test
    assert stale_aggregate_guard_446 not in test
    assert stale_aggregate_guard_445 not in test
    assert stale_aggregate_guard_444 not in test
    assert stale_aggregate_guard_443 not in test
    assert stale_aggregate_guard_442 not in test
    assert stale_aggregate_guard_441 not in test
    assert stale_aggregate_guard_440 not in test
    assert stale_aggregate_guard_439 not in test
    assert stale_aggregate_guard_438 not in test
    assert stale_aggregate_guard_437 not in test
    assert stale_aggregate_guard_436 not in test
    assert stale_aggregate_guard_435 not in test
    assert stale_aggregate_guard_434 not in test
    assert stale_aggregate_guard_433 not in test
    assert stale_aggregate_guard_432 not in test
    assert stale_aggregate_guard_431 not in test
    assert stale_aggregate_guard_430 not in test
    assert stale_aggregate_guard_429 not in test
    assert stale_aggregate_guard_428 not in test
    assert stale_aggregate_guard_426 not in test
    assert stale_aggregate_guard_427 not in test
    assert stale_aggregate_guard_425 not in test
    assert stale_aggregate_guard_421 not in test
    assert stale_aggregate_guard_422 not in test
    assert stale_aggregate_guard_423 not in test
    assert stale_aggregate_guard_424 not in test
    forbidden_glob = "." + "glob" + "("
    forbidden_rglob = "." + "rgl" + "ob" + "("
    assert forbidden_glob not in test
    assert forbidden_rglob not in test
    forbidden_iterdir = "iter" + "dir("
    forbidden_os_walk = "os" + "." + "walk"
    assert forbidden_iterdir not in test
    assert forbidden_os_walk not in test


def test_attention_verification_commands_match_current_test_layout():
    text = ATTENTION_DOC.read_text(encoding="utf-8")
    test_section = text.split("### 测试\n", 1)[1].split("\n### ", 1)[0]

    assert [line for line in test_section.splitlines() if line.startswith("- ")] == [
        "- `python -m pytest tests/test_hermes_tavern_*.py -q -o 'addopts=' -p no:cacheprovider`",
        "- `python -m pytest -q -o 'addopts=' -p no:cacheprovider`",
        "- fixtures live under `tests/fixtures/cards/`",
    ]
    assert "tests/plugins/" not in text
    assert "scripts/run_tests.sh" not in text
    assert (REPO_ROOT / "tests" / "fixtures" / "cards").is_dir()
