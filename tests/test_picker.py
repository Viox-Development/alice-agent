from __future__ import annotations

from alice.providers import picker


def test_classify_reads_the_task():
    assert picker.classify("Kurumsal sayfalar: about.html ve CSS tasarım sistemi") == "design"
    assert picker.classify("Ödeme akışını servis katmanına taşı, birim testlerini yaz") == "code"
    assert picker.classify("Tüm siteyi baştan sona gez, denetle, kırık linkleri doğrula") == "review"
    assert picker.classify("README güncelle, kullanım kılavuzu yaz") == "writing"
    assert picker.classify("Değişkenleri yeniden adlandır") == "light"
    assert picker.classify("") == "code"


class Orders:
    """Just what the picker reads of a router."""

    def __init__(self, **chains):
        self.chains = chains

    def chain(self, role):
        return list(self.chains[role])  # KeyError for a role that isn't set up, like the real router


def test_a_task_takes_the_order_of_the_job_it_is():
    r = Orders(brain=["p:big", "p:mid"], fast=["p:small", "p:mid"], vision=["p:eyes", "p:big"])
    assert picker.chain_for(r, "light") == ["p:small", "p:mid", "p:big"]
    assert picker.chain_for(r, "vision") == ["p:eyes", "p:big", "p:mid"]
    for domain in ("code", "design", "review", "writing"):
        assert picker.chain_for(r, domain) == ["p:big", "p:mid"]


def test_a_job_that_is_not_set_up_leaves_the_main_order():
    assert picker.chain_for(Orders(brain=["p:big"]), "vision") == ["p:big"]
