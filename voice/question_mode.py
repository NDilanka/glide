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
        help="Use one local transcription of each short interruption while Stop listens separately",
    )


def check_question_mode(parser, args):
    if args.cross_check and not args.question_model:
        parser.error("--cross-check requires --question-model")
    if args.direct_questions and not args.question_model:
        parser.error("--direct-questions requires --question-model")
