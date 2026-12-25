# -*- coding: utf-8 -*-
"""Transactional mail with bot-template suppression."""

import logging

from flask_security import MailUtil

from ..domain.registration import should_suppress_email_template

logger = logging.getLogger(__name__)


class SpkrepoMailUtil(MailUtil):
    """MailUtil that drops bot-triggered registration emails.

    Wired in via ``Security(mail_util_cls=SpkrepoMailUtil)`` (see ext.py).
    """

    def send_mail(self, template, subject, recipient, sender, body, html, **kwargs):
        """Drop suppressed bot templates, otherwise send normally.

        Matches on the template's base name so the suppression holds wherever
        Flask-Security keeps its email templates. Returns ``None`` without
        sending when the template is suppressed; otherwise delegates to
        :meth:`flask_security.MailUtil.send_mail`.
        """
        if should_suppress_email_template(template):
            logger.warning(
                "Suppressed bot registration email %r to %r", template, recipient
            )
            return
        return super().send_mail(
            template, subject, recipient, sender, body, html, **kwargs
        )
