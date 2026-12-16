"""Options shared by the conversation panel and its offline checks."""


def add_question_mode(parser):
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--cross-check",
        action="store_true",
        help="Require two local recognizers to agree before answering an interruption",
    )
    mode.add_argument(
        "--direct-questions",
        action="store_true",
        help="Transcribe short interruptions locally. With a Parakeet folder, review the wording and choose Ask locally.",
    )


def check_question_mode(parser, args):
    from .question_verifier import is_parakeet_directory

    try:
        parakeet = is_parakeet_directory(args.question_model)
    except ValueError as exc:
        parser.error(str(exc))
    if parakeet and not args.direct_questions:
        parser.error("Parakeet question drafts require --direct-questions.")
    if parakeet and getattr(args, "compare_questions", False):
        parser.error("--compare-questions requires a local Whisper model.")
    if args.cross_check and not args.question_model:
        parser.error("--cross-check requires --question-model")
    if args.direct_questions and not args.question_model:
        parser.error("--direct-questions requires --question-model")
