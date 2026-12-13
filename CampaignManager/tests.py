"""Tests of the house rules (data-model.md, «Game rules»: 2, 3, 5, 6 and 16) and of
what players may see (spec, section 6).

    python manage.py test CampaignManager
"""
import datetime
import importlib
import io
import json
import re
import tempfile
from decimal import Decimal
from pathlib import Path
from unittest import mock

from django.apps import apps as django_apps
from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.db.models import F
from django.utils import timezone

from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.http import Http404
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils.html import escape

from almacen.models import Objeto
from almacen.servicios import id_de_url, ids_en_uso
from almacen.tests import almacen_temporal

from . import ambience, bespoke, counters, rules, weapon_photos, weather
from .models import (
    Rumour, RumourCategory, WeatherRegion,
    Ability, ActiveEffect, Armor, ArmorDamage, ArmorType, Attack, BoardCard, Campaign, Character, CharacterAbility, CharacterClass,
    ClassAbility, ClassAddon, Combatant, Counter, CounterValue, Effect, Encounter, Inventory, Item, Map, MapLocation, Page, PartyMove, Post, Quest, QuestObjective,
    Notification, Race, Session, Spell, Subclass, SubclassAbility, Subrace, TimelineEvent, TimelineEventImage, UniqueSkill, User, Weapon,
)
from .permissions import npc_templates_for, user_campaigns, visible_characters
from .services import add_condition
from .views_characters import hit_die, level_up_plan

AJAX = {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest"}


class RulesData(TestCase):
    """A small world built by hand: one race, one class, two campaigns, armor and weapons."""

    @classmethod
    def setUpTestData(cls):
        cls.master = User.objects.create_user("master", password="x")
        cls.player = User.objects.create_user("player", password="x")
        cls.race = Race.objects.create(name="Humano", speed=10)
        cls.char_class = CharacterClass.objects.create(name="Guerrero", primary_ability="Fuerza")
        cls.campaign = Campaign.objects.create(name="Una", start_date=datetime.date(2026, 1, 1))
        cls.other_campaign = Campaign.objects.create(name="Otra", start_date=datetime.date(2026, 1, 1))
        for campaign in (cls.campaign, cls.other_campaign):
            campaign.masters.add(cls.master)
            campaign.players.add(cls.player)
        cls.heavy = ArmorType.objects.create(type="Pesada", ap=3, magic_ap=0)
        cls.light = ArmorType.objects.create(type="Ligera", ap=1, magic_ap=1)
        cls.mail = cls.armor_template("Cota de mallas", cls.heavy, ap=2, magic_ap=1)
        cls.robe = cls.armor_template("Túnica", cls.light, ap=0, magic_ap=3)
        cls.sword = Item.objects.create(name="Espada")
        Weapon.objects.create(item=cls.sword, to_hit="2 + str")
        cls.axe = Item.objects.create(name="Hacha")
        Weapon.objects.create(item=cls.axe, to_hit="str")

    @classmethod
    def armor_template(cls, name, armor_type, ap, magic_ap):
        item = Item.objects.create(name=name)
        Armor.objects.create(item=item, armor_type=armor_type, ap=ap, magic_ap=magic_ap)
        return item

    def character(self, name="Brom", campaigns=(), **fields):
        values = dict(name=name, race=self.race, char_class=self.char_class, player=self.player, hp=20, temp_hp=20,
                      ac=12, strength=16, dexterity=12, constitution=14, intelligence=10, wisdom=10, charisma=8)
        values.update(fields)
        character = Character.objects.create(**values)
        character.campaigns.set(campaigns)
        return character

    def carry(self, character, template, equipped=False):
        """Give the character its own copy of a weapon or armor (game rule 12)."""
        copy = template.make_copy()
        Inventory.objects.create(character=character, item=copy, quantity=1)
        if equipped:
            equipment = getattr(copy, "weapon", None) or copy.armor
            equipment.equipped = True
            equipment.full_clean()
            equipment.save()
        return copy


class ArmorPointsTests(RulesData):
    """Rule 2: maximum AP is calculated from the equipped armor; only the current AP is stored."""

    def test_max_ap_is_armor_plus_armor_type(self):
        brom = self.character()
        self.carry(brom, self.mail, equipped=True)
        self.assertEqual(brom.max_ap, 2 + 3)
        self.assertEqual(brom.max_magic_ap, 1 + 0)

    def test_no_armor_means_no_ap(self):
        brom = self.character()
        self.carry(brom, self.mail)  # carried, not worn
        self.assertEqual(brom.max_ap, 0)
        self.assertEqual(brom.max_magic_ap, 0)

    def test_ap_and_armor_class_are_different(self):
        brom = self.character(ac=17, temp_ap=1)
        self.carry(brom, self.robe, equipped=True)
        self.assertEqual((brom.ac, brom.temp_ap, brom.max_ap), (17, 1, 1))

    def test_max_ap_is_not_a_field(self):
        field_names = {field.name for field in Character._meta.get_fields()}
        self.assertIn("temp_ap", field_names)
        self.assertNotIn("max_ap", field_names)
        self.assertNotIn("ap", field_names)

    def test_sheet_restores_and_caps_ap_at_the_calculated_maximum(self):
        brom = self.character(campaigns=[self.campaign], temp_ap=0)
        self.carry(brom, self.mail, equipped=True)
        self.client.force_login(self.player)
        url = reverse("sheet_action", args=[self.campaign.pk, brom.pk])
        self.client.post(url, {"accion": "ap_restaurar"}, **AJAX)
        brom.refresh_from_db()
        self.assertEqual(brom.temp_ap, 5)
        self.client.post(url, {"accion": "ap_mas"}, **AJAX)
        brom.refresh_from_db()
        self.assertEqual(brom.temp_ap, 5)


class ArmorDamageTests(TestCase):
    """Rule 3: penetrante ignores AP without changing it; triturante subtracts AP after the damage."""

    def test_penetrating_ignores_ap_and_leaves_it_unchanged(self):
        damages = [(ArmorDamage.Type.PENETRATING, 2)]
        self.assertEqual(rules.ap_against_attack(5, damages), 3)
        self.assertEqual(rules.ap_after_attack(5, damages), 5)

    def test_shredding_subtracts_after_the_damage(self):
        damages = [(ArmorDamage.Type.SHREDDING, 3)]
        self.assertEqual(rules.ap_against_attack(5, damages), 5)  # the damage meets the full AP
        self.assertEqual(rules.ap_after_attack(5, damages), 2)

    def test_both_types_deal_damage_against_unchanged_ap_then_shred(self):
        damages = [(ArmorDamage.Type.PENETRATING, 2), (ArmorDamage.Type.SHREDDING, 3)]
        self.assertEqual(rules.ap_against_attack(5, damages), 3)
        self.assertEqual(rules.ap_after_attack(5, damages), 2)

    def test_ap_never_goes_below_zero(self):
        self.assertEqual(rules.ap_against_attack(1, [(ArmorDamage.Type.PENETRATING, 4)]), 0)
        self.assertEqual(rules.ap_after_attack(1, [(ArmorDamage.Type.SHREDDING, 4)]), 0)

    def test_armor_damage_text(self):
        self.assertEqual(str(ArmorDamage(type=ArmorDamage.Type.SHREDDING, amount=3)), "Triturante 3")
        self.assertEqual(str(ArmorDamage(type=ArmorDamage.Type.PENETRATING, amount=2)), "Penetrante 2")


class EquipmentTests(RulesData):
    """Rule 5: several weapons, one armor; only what is in the character's inventory."""

    def test_several_weapons_can_be_equipped(self):
        brom = self.character()
        self.carry(brom, self.sword, equipped=True)
        self.carry(brom, self.axe, equipped=True)
        self.assertEqual(Weapon.objects.filter(equipped=True, item__inventory__character=brom).count(), 2)

    def test_only_one_armor_can_be_equipped(self):
        brom = self.character()
        self.carry(brom, self.mail, equipped=True)
        robe = self.carry(brom, self.robe)
        robe.armor.equipped = True
        with self.assertRaises(ValidationError):
            robe.armor.full_clean()

    def test_an_item_nobody_carries_cannot_be_equipped(self):
        loose = self.sword.make_copy()
        loose.weapon.equipped = True
        with self.assertRaises(ValidationError):
            loose.weapon.full_clean()

    def test_a_template_cannot_be_equipped(self):
        self.mail.armor.equipped = True
        with self.assertRaises(ValidationError):
            self.mail.armor.full_clean()

    def test_dropping_an_item_unequips_it(self):
        brom = self.character()
        mail = self.carry(brom, self.mail, equipped=True)
        Inventory.objects.filter(character=brom, item=mail).delete()
        mail.armor.refresh_from_db()
        self.assertFalse(mail.armor.equipped)
        self.assertEqual(brom.max_ap, 0)

    def test_sheet_swaps_armor_instead_of_wearing_two(self):
        brom = self.character(campaigns=[self.campaign])
        self.carry(brom, self.mail, equipped=True)
        robe = self.carry(brom, self.robe)
        self.client.force_login(self.player)
        row = Inventory.objects.get(character=brom, item=robe)
        self.client.post(reverse("sheet_action", args=[self.campaign.pk, brom.pk]), {"accion": "equipar", "valor": row.pk}, **AJAX)
        worn = Armor.objects.filter(equipped=True, item__inventory__character=brom)
        self.assertEqual([armor.item_id for armor in worn], [robe.pk])
        brom.refresh_from_db()
        self.assertEqual(brom.temp_ap, 1)

    def test_catalog_weapons_are_added_as_own_copies(self):
        brom = self.character(campaigns=[self.campaign])
        self.client.force_login(self.player)
        self.client.post(reverse("sheet_action", args=[self.campaign.pk, brom.pk]), {"accion": "anadir_objeto", "objeto": self.sword.pk}, **AJAX)
        carried = Inventory.objects.get(character=brom)
        self.assertEqual(carried.item.template_id, self.sword.pk)


class UniqueAbilityTests(RulesData):
    """Rule 6: a unique ability belongs to only one character per campaign."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.pact = Ability.objects.create(name="Pacto de la Ceniza", unique=True)

    def test_second_holder_in_the_same_campaign_is_rejected(self):
        self.character("Morwen", campaigns=[self.campaign]).abilities.add(self.pact)
        aria = self.character("Aria", campaigns=[self.campaign])
        row = CharacterAbility(character=aria, ability=self.pact)
        with self.assertRaises(ValidationError):
            row.full_clean()
        with self.assertRaises(ValidationError):
            aria.abilities.add(self.pact)

    def test_holders_in_different_campaigns_are_allowed(self):
        self.character("Morwen", campaigns=[self.campaign]).abilities.add(self.pact)
        aria = self.character("Aria", campaigns=[self.other_campaign])
        aria.abilities.add(self.pact)
        self.assertTrue(aria.abilities.filter(pk=self.pact.pk).exists())

    def test_joining_a_campaign_where_the_ability_is_taken_is_rejected(self):
        self.character("Morwen", campaigns=[self.campaign]).abilities.add(self.pact)
        aria = self.character("Aria", campaigns=[self.other_campaign])
        aria.abilities.add(self.pact)
        with self.assertRaises(ValidationError):
            aria.campaigns.add(self.campaign)

    def test_granted_unique_ability_counts_too(self):
        from .models import RaceAbility
        tiefling = Race.objects.create(name="Tiefling", speed=10)
        RaceAbility.objects.create(race=tiefling, ability=self.pact, level_required=1)
        self.character("Morwen", campaigns=[self.campaign], race=tiefling)
        aria = self.character("Aria", campaigns=[self.campaign])
        aria.race = tiefling
        with self.assertRaises(ValidationError):
            aria.full_clean()

    def test_npc_template_with_a_unique_ability_cannot_be_copied(self):
        villain = self.character("Morwen", is_npc=True, player=None)
        villain.abilities.add(self.pact)
        with self.assertRaises(ValueError):
            villain.make_copy()


# ---------------------------------------------------------------------------
# Visibility (spec, section 6): with the demo campaign
# ---------------------------------------------------------------------------

class LevelUpData(RulesData):
    """A wizard class with a subclass, a class ability at level 2 and spells, and helpers."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.wizard = CharacterClass.objects.create(name="Mago", primary_ability="Inteligencia", magic="completa",
                                                   description="Dado de puntos de golpe: 1d6 por nivel de mago.")
        cls.evoker = Subclass.objects.create(name="Evocador", char_class=cls.wizard)
        Subclass.objects.create(name="Adivino", char_class=cls.wizard)
        ClassAbility.objects.create(char_class=cls.wizard, ability=Ability.objects.create(name="Académico"), level_required=2)
        spell = dict(casting_time="1 acción", duration="Instantáneo")
        cls.cantrip = Spell.objects.create(name="Rayo de escarcha", level=0, **spell)
        cls.missile = Spell.objects.create(name="Proyectil mágico", level=1, **spell)
        cls.shield = Spell.objects.create(name="Escudo", level=1, **spell)
        cls.misty_step = Spell.objects.create(name="Paso brumoso", level=2, **spell)
        cls.wizard.spells.set([cls.cantrip, cls.missile, cls.shield, cls.misty_step])

    def mage(self, name="Aria", **fields):
        # Constitution 14: +2.
        return self.character(name, campaigns=[self.campaign], char_class=self.wizard, **fields)

    def level_up(self, character, user=None, **data):
        self.client.force_login(user or self.player)
        data = {"nivel": character.level + 1, "hp_roll": "3", **data}
        return self.client.post(reverse("level_up", args=[self.campaign.pk, character.pk]), data)


class LevelUpTests(LevelUpData):
    """The master gives XP; the level waits until the player levels up from the
    sheet, one level at a time, with that level's choices (game rule 16, Aegis)."""

    def test_master_xp_does_not_change_the_level(self):
        aria = self.mage()
        self.client.force_login(self.master)
        self.client.post(reverse("sheet_action", args=[self.campaign.pk, aria.pk]), {"accion": "xp_dar", "cantidad": "300"}, **AJAX)
        aria.refresh_from_db()
        self.assertEqual((aria.xp, aria.level, aria.can_level_up), (300, 1, True))
        self.client.force_login(self.player)
        response = self.client.get(reverse("sheet", args=[self.campaign.pk, aria.pk]))
        self.assertContains(response, reverse("level_up", args=[self.campaign.pk, aria.pk]))

    def test_players_cannot_give_xp(self):
        aria = self.mage()
        self.client.force_login(self.player)
        response = self.client.post(reverse("sheet_action", args=[self.campaign.pk, aria.pk]),
                                    {"accion": "xp_dar", "cantidad": "300"}, **AJAX)
        self.assertEqual(response.status_code, 403)
        aria.refresh_from_db()
        self.assertEqual(aria.xp, 0)

    def test_party_xp_goes_to_the_ticked_characters(self):
        aria, brom = self.mage(), self.character("Brom", campaigns=[self.campaign])
        url = reverse("party_xp", args=[self.campaign.pk])
        self.client.force_login(self.player)
        self.assertEqual(self.client.post(url, {"cantidad": "300", "personajes": [aria.pk]}).status_code, 403)
        self.client.force_login(self.master)
        self.client.post(url, {"cantidad": "300", "personajes": [aria.pk]})
        aria.refresh_from_db()
        brom.refresh_from_db()
        self.assertEqual((aria.xp, brom.xp), (300, 0))

    def test_level_up_needs_the_xp(self):
        aria = self.mage(xp=299)
        self.client.force_login(self.player)
        response = self.client.get(reverse("level_up", args=[self.campaign.pk, aria.pk]))
        self.assertRedirects(response, reverse("sheet", args=[self.campaign.pk, aria.pk]))
        self.level_up(aria)
        aria.refresh_from_db()
        self.assertEqual(aria.level, 1)

    def test_players_cannot_level_up_other_characters(self):
        other = User.objects.create_user("other", password="x")
        self.campaign.players.add(other)
        aria = self.mage(xp=300, player=other)
        self.assertEqual(self.level_up(aria).status_code, 403)
        aria.refresh_from_db()
        self.assertEqual(aria.level, 1)

    def test_hit_points_are_the_1d4_rolled_at_the_table_plus_constitution(self):
        aria = self.mage(xp=300, hp=20, temp_hp=15)
        self.client.force_login(self.player)
        self.assertContains(self.client.get(reverse("level_up", args=[self.campaign.pk, aria.pk])), "Académico")
        self.level_up(aria, hp_roll="3")
        aria.refresh_from_db()
        # 3 on the 1d4 + Constitution 2, whatever the class's hit die (d6). Current hit points go up the same.
        self.assertEqual((aria.level, aria.hp, aria.temp_hp), (2, 25, 20))

    def test_the_1d4_result_goes_from_1_to_4(self):
        aria = self.mage(xp=300, hp=20, temp_hp=20, constitution=6)  # Constitution -2
        for wrong in ("", "0", "5"):
            self.assertContains(self.level_up(aria, hp_roll=wrong), "1d4")
            aria.refresh_from_db()
            self.assertEqual(aria.level, 1)
        self.level_up(aria, hp_roll="1")
        aria.refresh_from_db()
        # 1 - 2 is below 1: a new level always adds at least 1 hit point.
        self.assertEqual((aria.level, aria.hp), (2, 21))

    def test_the_subclass_is_chosen_at_level_3(self):
        aria = self.mage(xp=900, level=2)
        response = self.level_up(aria)
        self.assertContains(response, "Elige una subclase o «Otra subclase».")
        aria.refresh_from_db()
        self.assertEqual(aria.level, 2)
        self.level_up(aria, subclass=self.evoker.pk)
        aria.refresh_from_db()
        self.assertEqual((aria.level, aria.subclass), (3, self.evoker))

    def test_another_subclass_written_on_levelling_up(self):
        aria = self.mage(xp=900, level=2)
        self.level_up(aria, subclass="otra", subclass_name="Cronomante")
        aria.refresh_from_db()
        self.assertEqual((aria.level, aria.subclass.name, aria.subclass.char_class, aria.subclass.bespoke),
                         (3, "Cronomante", self.wizard, True))
        # Written by its player: provisional, and the masters are told.
        self.assertEqual(aria.answers_review, Character.AnswersReview.PENDIENTE)
        self.assertTrue(Notification.objects.filter(campaign=self.campaign, text__contains="subclase «Cronomante»").exists())

    def test_ability_score_improvement_and_constitution_for_every_level(self):
        aria = self.mage(xp=2700, level=3, subclass=self.evoker, hp=20, temp_hp=20, intelligence=19)
        self.assertContains(self.level_up(aria, asi_first="intelligence", asi_second="intelligence"), "no puede pasar de 20")
        aria.refresh_from_db()
        self.assertEqual((aria.level, aria.intelligence), (3, 19))
        self.level_up(aria, asi_first="constitution", asi_second="constitution")
        aria.refresh_from_db()
        # Constitution 14 -> 16 (+3): 3 on the 1d4 + 3 for level 4, and +1 for each of the 3 levels already had.
        self.assertEqual((aria.level, aria.constitution, aria.hp), (4, 16, 20 + 6 + 3))

    def test_feats_or_the_improvement_every_4_levels(self):
        self.assertEqual([level for level in range(1, 21) if rules.is_feat_level(level)], [4, 8, 12, 16, 20])
        tough = Ability.objects.create(name="Duro", feat=True, description="+2 puntos de golpe por nivel.")
        Ability.objects.create(name="Don del destino", feat=True, feat_min_level=19)
        aria = self.mage(xp=300)
        self.client.force_login(self.player)
        page = self.client.get(reverse("level_up", args=[self.campaign.pk, aria.pk]))
        self.assertNotContains(page, 'name="choice"')  # level 2: nothing to choose
        self.assertNotContains(page, 'name="asi_first"')
        aria = self.mage(xp=2700, level=3, subclass=self.evoker, name="Lira")
        page = self.client.get(reverse("level_up", args=[self.campaign.pk, aria.pk]))
        self.assertContains(page, "Duro")
        self.assertNotContains(page, "Don del destino")  # epic boons from level 20
        self.assertContains(self.level_up(aria), "Elige la mejora de característica o una dote.")
        self.assertContains(self.level_up(aria, choice="caracteristica"), "Elige a qué característica va este punto.")
        aria.refresh_from_db()
        self.assertEqual(aria.level, 3)
        self.level_up(aria, choice=str(tough.pk), asi_first="strength", asi_second="strength")
        aria.refresh_from_db()
        # The feat instead of the improvement: the scores do not change.
        self.assertEqual((aria.level, aria.strength), (4, 16))
        self.assertTrue(aria.characterability_set.filter(ability=tough).exists())

    def test_spells_are_given_by_the_master(self):
        aria = self.mage(xp=300)
        self.client.force_login(self.player)
        self.assertNotContains(self.client.get(reverse("level_up", args=[self.campaign.pk, aria.pk])), self.missile.name)
        url = reverse("sheet_action", args=[self.campaign.pk, aria.pk])
        self.assertEqual(self.client.post(url, {"accion": "conjuro_ensenar", "conjuro": self.missile.pk}, **AJAX).status_code, 403)
        self.client.force_login(self.master)
        self.client.post(url, {"accion": "conjuro_ensenar", "conjuro": self.missile.pk}, **AJAX)
        self.assertEqual(list(aria.spells.all()), [self.missile])
        self.assertTrue(self.client.post(url, {"accion": "conjuro_ensenar", "conjuro": self.missile.pk}, **AJAX).json()["error"])
        self.client.post(url, {"accion": "conjuro_olvidar", "conjuro": self.missile.pk}, **AJAX)
        self.assertFalse(aria.spells.exists())

    def test_drained_magic_cannot_be_used(self):
        aria = self.mage(magic_points=2)
        aria.spells.add(self.cantrip, self.missile)
        drained = Effect.objects.create(name="Drenado mágico", gif="drenado")
        add_condition(drained, 2, character=aria)
        url = reverse("sheet_action", args=[self.campaign.pk, aria.pk])
        self.client.force_login(self.player)
        for data in ({"accion": "lanzar", "conjuro": self.missile.pk}, {"accion": "lanzar", "conjuro": self.cantrip.pk},
                     {"accion": "magia_gastar"}):
            answer = self.client.post(url, data, **AJAX).json()
            self.assertTrue(answer["error"])
            self.assertIn("Drenado mágico", answer["msg"])
        aria.refresh_from_db()
        self.assertEqual(aria.magic_points, 2)
        ActiveEffect.objects.filter(character=aria).delete()
        self.assertFalse(self.client.post(url, {"accion": "lanzar", "conjuro": self.missile.pk}, **AJAX).json().get("error"))

    def test_magic_points_come_from_the_class_and_the_level(self):
        self.assertEqual([rules.class_magic_points(kind, 5) for kind in ("completa", "media", "pacto", "ninguna")], [16, 8, 6, 0])
        aria = self.mage(xp=300, magic_points=2)
        self.assertEqual((aria.magic_points_max, aria.has_magic), (2, True))
        self.assertFalse(self.character("Brom").has_magic)  # this Guerrero has no magic
        self.level_up(aria)
        aria.refresh_from_db()
        # Level 2: 3. The current points go up the same as the maximum.
        self.assertEqual((aria.level, aria.magic_points, aria.magic_points_max), (2, 3, 3))

    def test_the_master_adjusts_the_magic_points(self):
        aria, brom = self.mage(magic_points=2), self.character("Brom", campaigns=[self.campaign])
        url = reverse("sheet_action", args=[self.campaign.pk, aria.pk])
        self.client.force_login(self.player)
        self.assertEqual(self.client.post(url, {"accion": "magia_ajuste", "ajuste": "3"}, **AJAX).status_code, 403)
        self.client.force_login(self.master)
        self.client.post(url, {"accion": "magia_ajuste", "ajuste": "3"}, **AJAX)
        aria.refresh_from_db()
        self.assertEqual((aria.magic_points_bonus, aria.magic_points_max, aria.magic_points), (3, 5, 5))
        self.client.post(url, {"accion": "magia_ajuste", "ajuste": "-10"}, **AJAX)
        aria.refresh_from_db()
        self.assertEqual((aria.magic_points_max, aria.magic_points, aria.has_magic), (0, 0, False))
        # A class without magic can get some from the master.
        self.client.post(reverse("sheet_action", args=[self.campaign.pk, brom.pk]), {"accion": "magia_ajuste", "ajuste": "4"}, **AJAX)
        brom.refresh_from_db()
        self.assertEqual((brom.magic_points_max, brom.magic_points), (4, 4))

    def test_sending_the_form_twice_levels_up_once(self):
        aria = self.mage(xp=900, hp=20, temp_hp=20)
        data = {"nivel": 2, "hp_roll": "3"}
        url = reverse("level_up", args=[self.campaign.pk, aria.pk])
        self.client.force_login(self.player)
        self.client.post(url, data)
        self.client.post(url, data)
        aria.refresh_from_db()
        self.assertEqual((aria.level, aria.hp, aria.can_level_up), (2, 25, True))

    def test_a_unique_ability_of_the_new_level_is_checked(self):
        ward = Ability.objects.create(name="Guardián único", unique=True)
        rival = self.character("Rival", campaigns=[self.campaign])
        CharacterAbility.objects.create(character=rival, ability=ward)
        aria = self.mage(xp=300)
        ClassAbility.objects.create(char_class=self.wizard, ability=ward, level_required=2)
        self.assertContains(self.level_up(aria), "already has the unique ability")
        aria.refresh_from_db()
        self.assertEqual(aria.level, 1)


class UniqueSkillTests(RulesData):
    """The player proposes the unique skill, in the creator or later from the sheet;
    a master approves it (changing it if needed) or rejects it (game rule 17)."""

    def create(self, user, **draft):
        from django.test import RequestFactory
        from . import views_characters
        request = RequestFactory().post("/")
        request.user = user
        scores = dict(strength=15, dexterity=14, constitution=13, intelligence=12, wisdom=10, charisma=8)
        draft = {"name": "Lira", "race": self.race.pk, "char_class": self.char_class.pk, "scores": scores, **draft}
        return views_characters._create_character(request, self.campaign, draft)

    def act(self, user, character, **data):
        self.client.force_login(user)
        return self.client.post(reverse("sheet_action", args=[self.campaign.pk, character.pk]), data, **AJAX)

    def test_proposed_in_the_creator(self):
        lira = self.create(self.player, skill_name="Ojo de halcón", skill_description="Ve en la oscuridad total.")
        self.assertEqual((lira.unique_skill.status, lira.unique_skill.ability), (UniqueSkill.Status.PENDIENTE, None))
        self.assertFalse(lira.abilities.exists())
        # Without one, the character is created all the same.
        self.assertFalse(UniqueSkill.objects.filter(character=self.create(self.player, name="Sin")).exists())

    def test_a_master_creating_the_character_approves_it(self):
        lira = self.create(self.master, skill_name="Ojo de halcón", skill_description="Ve en la oscuridad total.")
        skill = lira.unique_skill
        self.assertEqual(skill.status, UniqueSkill.Status.APROBADA)
        self.assertTrue(skill.ability.unique)
        self.assertEqual(list(lira.abilities.all()), [skill.ability])

    def test_proposed_later_from_the_sheet_and_approved_with_changes(self):
        brom = self.character(campaigns=[self.campaign])
        response = self.act(self.player, brom, accion="unica_proponer", name="", description="Algo")
        self.assertTrue(response.json()["error"])
        self.act(self.player, brom, accion="unica_proponer", name="Puño de piedra", description="Rompe muros de un golpe.")
        skill = UniqueSkill.objects.get(character=brom)
        self.assertEqual(skill.status, UniqueSkill.Status.PENDIENTE)
        self.assertEqual(self.act(self.player, brom, accion="unica_aprobar", name="X", description="Y").status_code, 403)
        # The master sees it waiting in «Personajes», with the menu badge.
        self.client.force_login(self.master)
        page = self.client.get(reverse("characters", args=[self.campaign.pk]))
        self.assertContains(page, "Puño de piedra")
        self.assertContains(page, 'class="insignia">1<')
        self.client.post(reverse("unique_skill_review", args=[self.campaign.pk, skill.pk]),
                         {"accion": "aprobar", "name": "Puño de roca", "description": "Rompe una puerta de un golpe.", "nota": "Solo puertas."})
        skill.refresh_from_db()
        self.assertEqual((skill.status, skill.ability.name, skill.ability.unique, skill.master_note),
                         (UniqueSkill.Status.APROBADA, "Puño de roca", True, "Solo puertas."))
        self.assertTrue(brom.characterability_set.filter(ability=skill.ability).exists())
        self.client.force_login(self.player)
        sheet = self.client.get(reverse("sheet", args=[self.campaign.pk, brom.pk]) + "?tab=feats")
        self.assertContains(sheet, "habilidad-unica")
        self.assertContains(sheet, "Puño de roca")
        # One per character.
        self.assertTrue(self.act(self.player, brom, accion="unica_proponer", name="Otra", description="Otra.").json()["error"])

    def test_rejected_with_a_note_and_proposed_again(self):
        brom = self.character(campaigns=[self.campaign])
        self.act(self.player, brom, accion="unica_proponer", name="Inmortal", description="No puede morir.")
        self.act(self.master, brom, accion="unica_rechazar", nota="Demasiado fuerte.")
        skill = UniqueSkill.objects.get(character=brom)
        self.assertEqual((skill.status, skill.master_note), (UniqueSkill.Status.RECHAZADA, "Demasiado fuerte."))
        self.assertFalse(brom.abilities.exists())
        self.client.force_login(self.player)
        self.assertContains(self.client.get(reverse("sheet", args=[self.campaign.pk, brom.pk]) + "?tab=feats"), "Demasiado fuerte.")
        self.act(self.player, brom, accion="unica_proponer", name="Duro de pelar", description="Una vez al día, queda a 1 de vida.")
        skill.refresh_from_db()
        self.assertEqual((skill.status, skill.name, skill.master_note), (UniqueSkill.Status.PENDIENTE, "Duro de pelar", ""))

    def test_a_master_gives_one_directly(self):
        brom = self.character(campaigns=[self.campaign])
        self.act(self.master, brom, accion="unica_proponer", name="Puño de piedra", description="Rompe muros.")
        self.assertEqual(UniqueSkill.objects.get(character=brom).status, UniqueSkill.Status.APROBADA)


class RulesetTests(LevelUpData):
    """Each campaign plays with Aegis (ours, the default) or the standard SRD 5.2.1."""

    def setUp(self):
        self.campaign.ruleset = Campaign.Ruleset.SRD
        self.campaign.save()

    def test_aegis_is_the_default_and_only_masters_change_it(self):
        self.assertEqual(Campaign.objects.create(name="Nueva", start_date=datetime.date(2026, 1, 1)).ruleset, "aegis")
        url = reverse("campaign_ruleset", args=[self.campaign.pk])
        self.client.force_login(self.player)
        self.assertEqual(self.client.post(url, {"reglamento": "aegis"}).status_code, 403)
        self.client.force_login(self.master)
        self.client.post(url, {"reglamento": "aegis"})
        self.campaign.refresh_from_db()
        self.assertTrue(self.campaign.is_aegis)

    def test_srd_hit_points_use_the_class_hit_die(self):
        aria = self.mage(xp=300, hp=20, temp_hp=20)
        self.level_up(aria, hp_method="fijo", hp_roll="")  # no 1d4 in the SRD
        aria.refresh_from_db()
        # d6: fixed value 4, + Constitution 2.
        self.assertEqual((aria.level, aria.hp), (2, 26))
        lira = self.mage("Lira", xp=300, hp=20, temp_hp=20)
        self.level_up(lira, hp_method="tirar")
        lira.refresh_from_db()
        self.assertIn(lira.hp - 20, range(1 + 2, 6 + 2 + 1))

    def test_srd_feat_levels(self):
        self.assertEqual([lv for lv in range(1, 21) if rules.is_feat_level(lv, rules.SRD, "Guerrero")], [4, 6, 8, 12, 14, 16, 19])
        self.assertEqual([lv for lv in range(1, 21) if rules.is_feat_level(lv, rules.SRD, "Mago")], [4, 8, 12, 16, 19])

    def test_srd_new_spells_follow_the_class_table(self):
        # Mago 1 -> 2: one more prepared spell, no cantrip, highest slot 1.
        self.assertEqual(rules.srd_new_spells("Mago", 2), (0, 1))
        aria = self.mage(xp=300)
        self.client.force_login(self.player)
        page = self.client.get(reverse("level_up", args=[self.campaign.pk, aria.pk])).content.decode()
        self.assertIn(f'name="spells" value="{self.missile.pk}"', page)
        self.assertNotIn(f'name="spells" value="{self.cantrip.pk}"', page)
        self.assertNotIn(f'name="spells" value="{self.misty_step.pk}"', page)
        self.assertContains(self.level_up(aria, hp_method="fijo", spells=[self.missile.pk, self.shield.pk]), "como mucho 1")
        self.level_up(aria, hp_method="fijo", spells=[self.missile.pk])
        aria.refresh_from_db()
        self.assertEqual((aria.level, list(aria.spells.all())), (2, [self.missile]))

    def test_unique_skills_are_aegis_only(self):
        aria = self.mage()
        self.client.force_login(self.player)
        sheet = self.client.get(reverse("sheet", args=[self.campaign.pk, aria.pk]) + "?tab=feats")
        self.assertNotContains(sheet, "habilidad-unica")
        response = self.client.post(reverse("sheet_action", args=[self.campaign.pk, aria.pk]),
                                    {"accion": "unica_proponer", "name": "X", "description": "Y"}, **AJAX)
        self.assertTrue(response.json()["error"])
        self.assertFalse(UniqueSkill.objects.filter(character=aria).exists())
        # The creator skips its step.
        creator = reverse("creator", args=[self.campaign.pk])
        self.assertRedirects(self.client.get(creator + "?paso=5"), creator + "?paso=6", fetch_redirect_response=False)


class DemoData(TestCase):
    fixtures = ["datos_iniciales_srd", "armas_caseras", "clases_aegis", "demo_campana"]

    @classmethod
    def setUpTestData(cls):
        cls.corona = Campaign.objects.get(name="La Corona de Ceniza")
        cls.lucia = User.objects.get(username="lucia")
        cls.carlos = User.objects.get(username="carlos")

    def player(self):
        self.client.force_login(self.lucia)
        return self.client

    def url(self, name, *args):
        return reverse(name, args=[self.corona.pk, *args])


class HiddenContentTests(DemoData):
    """Nothing hidden reaches a player: not in the HTML, not in the JSON."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        # The demo has no hidden adventures nor secrets on adventures and events: add some.
        first = Session.objects.filter(campaign=cls.corona).order_by("number").first()
        hidden = Quest.objects.create(campaign=cls.corona, title="El pacto que nadie firmó", start_session=first,
                                      description="Morwen compra a los guardias del faro.", hidden=True)
        QuestObjective.objects.create(quest=hidden, text="Descubrir quién paga a los guardias")
        Quest.objects.filter(campaign=cls.corona, hidden=False).update(secret="La corona entera es una réplica de cobre.")
        TimelineEvent.objects.filter(campaign=cls.corona, hidden=False).update(secret="El orco del faro era un espía de la torre.")

    def viewer(self):
        """Who reads the pages as a player: Lucía (a master looking as one, in MasterAsPlayerTests)."""
        return self.lucia

    def as_master(self):
        self.client.force_login(self.carlos)

    def secrets(self):
        """Texts only the masters may read (whispers to others included)."""
        corona = self.corona
        viewer = self.viewer()
        texts = []
        texts += QuestObjective.objects.filter(quest__campaign=corona, hidden=True, done=False).values_list("text", flat=True)
        texts += BoardCard.objects.filter(campaign=corona, classified=True, revealed=False).values_list("text", flat=True)
        texts += Page.objects.filter(campaign=corona).exclude(secret="").values_list("secret", flat=True)
        texts += Page.objects.filter(campaign=corona, revealed=False).exclude(body="").values_list("body", flat=True)
        texts += TimelineEvent.objects.filter(campaign=corona, hidden=True).exclude(description="").values_list("description", flat=True)
        texts += TimelineEvent.objects.filter(campaign=corona).exclude(secret="").values_list("secret", flat=True)
        texts += Quest.objects.filter(campaign=corona).exclude(secret="").values_list("secret", flat=True)
        for quest in Quest.objects.filter(campaign=corona, hidden=True):
            texts += [quest.title, quest.description, *quest.objectives.values_list("text", flat=True)]
        texts += Session.objects.filter(campaign=corona).exclude(master_notes="").values_list("master_notes", flat=True)
        texts += Session.objects.filter(campaign=corona, published=False).exclude(body="").values_list("body", flat=True)
        texts += Rumour.objects.filter(campaign=corona, published=False).values_list("text", flat=True)
        texts += (Post.objects.filter(scene__campaign=corona, whisper_to__isnull=False)
                  .exclude(author=viewer).exclude(whisper_to__player=viewer).values_list("text", flat=True))
        # Unique skills not approved yet of other players' characters, and the master's notes on them.
        others = UniqueSkill.objects.filter(character__campaigns=corona).exclude(character__player=viewer)
        texts += others.exclude(status=UniqueSkill.Status.APROBADA).values_list("description", flat=True)
        texts += others.exclude(master_note="").values_list("master_note", flat=True)
        # The longest plain piece of each: it survives HTML escaping, line breaks and [[links]].
        return {max(re.split(r"[\n<>&\"'\[\]]", text), key=len).strip()[:60] for text in texts if text.strip()}

    def pages(self):
        corona = self.corona
        urls = [self.url(name) for name in ("home", "diary", "diary_timeline", "diary_board", "diary_scenes",
                                            "world", "rumours", "map", "characters", "turns")]
        urls += [self.url("catalog") + f"?tipo={kind}&pnj=1" for kind in ("armas", "armaduras", "objetos", "conjuros", "rasgos")]
        urls += [self.url("diary_timeline") + f"?aventura={quest.pk}" for quest in corona.quests.all()]
        urls += [self.url("world") + f"?cat={category}" for category in ("lugar", "pnj", "faccion", "objeto", "historia")]
        urls += [self.url("diary_scene", scene.pk) for scene in corona.scenes.all()]
        urls += [self.url("world_page", page.slug) for page in Page.objects.filter(campaign=corona, revealed=True)]
        urls += [self.url("diary_board") + f"?nota={card.pk}" for card in corona.board_cards.all()]
        for map_ in corona.maps.all():
            urls += [self.url("map") + f"?mapa={map_.pk}&lugar={location.pk}" for location in map_.locations.all()]
        aria = Character.objects.get(name="Aria")
        urls += [self.url("sheet", aria.pk) + f"?tab={tab}" for tab in ("res", "act", "spells", "inv", "feats", "bio")]
        urls += [self.url("sheet", Character.objects.get(name="Kaida").pk) + "?tab=feats"]  # her unique skill is pending
        return urls

    def test_demo_has_secrets_to_hide(self):
        self.assertGreaterEqual(len(self.secrets()), 8)

    def test_no_secret_in_any_page_or_json(self):
        client = self.player()
        secrets = self.secrets()
        for url in self.pages():
            for headers in ({}, AJAX):
                response = client.get(url, **headers)
                self.assertEqual(response.status_code, 200, url)
                body = response.content.decode()
                if response.get("Content-Type", "").startswith("application/json"):
                    body = json.dumps(response.json(), ensure_ascii=False)
                for secret in secrets:
                    self.assertFalse(secret in body, f"{secret!r} leaked in {url}")

    def test_the_master_does_see_them(self):
        self.client.force_login(self.carlos)
        hidden_pages = [self.url("world_page", page.slug) for page in Page.objects.filter(campaign=self.corona, revealed=False)]
        body = "".join(self.client.get(url).content.decode() for url in self.pages() + hidden_pages)
        for secret in self.secrets():
            self.assertTrue(secret in body, f"the master does not see {secret!r}")

    def test_hidden_adventures_do_not_exist_for_players(self):
        quest = Quest.objects.get(campaign=self.corona, hidden=True)
        client = self.player()
        self.assertNotContains(client.get(self.url("diary")), quest.title)
        self.assertNotContains(client.get(self.url("diary_timeline") + f"?aventura={quest.pk}"), quest.title)
        self.assertNotContains(client.get(self.url("home")), quest.title)
        self.assertEqual(client.get(self.url("diary_quest_edit", quest.pk)).status_code, 403)
        self.as_master()
        self.assertContains(self.client.get(self.url("diary")), "OCULTA · solo la ves tú")

    def test_sessions_without_a_date(self):
        session = Session.objects.filter(campaign=self.corona, published=True).order_by("number").first()
        Session.objects.filter(pk=session.pk).update(played_on=None)
        for name in ("diary", "diary_timeline", "home"):
            self.assertEqual(self.player().get(self.url(name)).status_code, 200, name)

    def test_hidden_objective_text_is_not_sent(self):
        objective = QuestObjective.objects.filter(quest__campaign=self.corona, hidden=True, done=False).first()
        response = self.player().get(self.url("diary"))
        self.assertNotContains(response, objective.text)
        self.assertContains(response, "Objetivo oculto")

    def test_classified_note_content_is_not_sent(self):
        card = BoardCard.objects.filter(campaign=self.corona, classified=True, revealed=False).first()
        response = self.player().get(self.url("diary_board") + f"?nota={card.pk}", **AJAX)
        self.assertNotIn(card.text, json.dumps(response.json(), ensure_ascii=False))

    def test_hidden_pages_do_not_exist_for_players(self):
        page = Page.objects.filter(campaign=self.corona, revealed=False).first()
        client = self.player()
        self.assertEqual(client.get(self.url("world_page", page.slug)).status_code, 404)
        self.assertEqual(client.get(self.url("world_preview", page.slug)).status_code, 404)

    def test_hidden_map_locations_are_not_sent(self):
        response = self.player().get(self.url("map"))
        statuses = {location.status for location in response.context["md"]["locations"]}
        self.assertNotIn(MapLocation.Status.OCULTO, statuses)
        self.assertTrue(MapLocation.objects.filter(map__campaign=self.corona, status=MapLocation.Status.OCULTO).exists())

    def test_enemy_hit_points_are_not_sent_to_players(self):
        encounter = Encounter.objects.get(campaign=self.corona, active=True)
        enemy = Combatant.objects.filter(encounter=encounter, character__is_npc=True).first()
        html = self.player().get(self.url("turns"), **AJAX).json()["html"]
        self.assertNotIn(f'data-valor="vida-{enemy.pk}"', html)
        self.assertIn(enemy.display_name, html)


class MasterAsPlayerTests(HiddenContentTests):
    """«Vista de jugador» (player_view.py): the master, looking at the table as a player, gets every page as a player
    does. The tests above, with him (none of the secrets in any page or JSON); and the switch itself."""

    def viewer(self):
        return self.carlos

    def player(self):
        self.client.force_login(self.carlos)
        self.client.post(self.url("player_view"), {"ver": "jugador"})
        return self.client

    def as_master(self):
        """Back as the master: his session keeps the switch on (until he logs out), so he turns it off."""
        self.client.force_login(self.carlos)
        self.switch("master")

    def switch(self, ver, next_url=""):
        return self.client.post(self.url("player_view"), {"ver": ver, "next": next_url})

    def test_the_switch_is_in_the_header_of_masters_only(self):
        switch = f'action="{self.url("player_view")}"'
        self.client.force_login(self.carlos)
        self.assertContains(self.client.get(self.url("home")), switch)
        self.client.force_login(self.lucia)
        self.assertNotContains(self.client.get(self.url("home")), switch)
        self.assertEqual(self.switch("jugador").status_code, 403)
        self.assertNotIn("vista_de_jugador", self.client.session)

    def test_on_and_off_back_on_the_same_page(self):
        encounter = Encounter.objects.get(campaign=self.corona, active=True)
        enemy = Combatant.objects.filter(encounter=encounter, character__is_npc=True).first()
        hp = f'data-valor="vida-{enemy.pk}"'
        self.client.force_login(self.carlos)
        self.assertContains(self.client.get(self.url("turns")), hp)
        self.assertRedirects(self.switch("jugador", self.url("turns")), self.url("turns"))
        page = self.client.get(self.url("turns"))
        self.assertNotContains(page, hp)
        self.assertContains(page, 'class="franja-jugador"')
        self.assertContains(page, 'aria-checked="true"')
        self.assertNotContains(page, 'value="siguiente"')  # «Siguiente turno», the master's
        self.assertNotIn(hp, self.client.get(self.url("turns"), **AJAX).json()["html"])  # its refresh, too
        self.assertRedirects(self.switch("master", self.url("turns")), self.url("turns"))
        page = self.client.get(self.url("turns"))
        self.assertContains(page, hp)
        self.assertNotContains(page, 'class="franja-jugador"')

    def test_a_page_elsewhere_is_not_where_it_goes_back(self):
        self.client.force_login(self.carlos)
        self.assertRedirects(self.switch("jugador", "https://example.com/"), self.url("home"), fetch_redirect_response=False)

    def test_hidden_characters_are_not_there(self):
        brom = Character.objects.get(name="Brom")
        Character.objects.filter(pk=brom.pk).update(hidden=True)
        sheet = self.url("sheet", brom.pk)
        self.client.force_login(self.carlos)
        self.assertContains(self.client.get(self.url("characters")), sheet)
        self.player()
        self.assertNotContains(self.client.get(self.url("characters")), sheet)
        page = self.client.get(sheet)
        self.assertContains(page, "Tus jugadores no ven esto", status_code=404)
        self.assertContains(page, "Volver a verla como máster", status_code=404)

    def test_the_masters_pages_say_so_and_his_actions_are_not_his(self):
        client = self.player()
        self.assertContains(client.get(self.url("table_settings")), "Esto es solo del máster", status_code=403)
        response = client.post(self.url("turns_action"), {"accion": "siguiente"}, **AJAX)
        self.assertEqual(response.status_code, 403)

    def test_only_in_the_campaign_where_it_is_on(self):
        other = Campaign.objects.get(name="Ecos de Kioto")
        self.player()
        page = self.client.get(reverse("home", args=[other.pk]))
        self.assertContains(page, 'aria-checked="false"')
        self.assertNotContains(page, 'class="franja-jugador"')
        self.assertContains(self.client.get(self.url("home")), "vista de jugador")  # the campaigns' menu says where
        self.client.post(reverse("logout"))
        self.client.force_login(self.carlos)
        self.assertContains(self.client.get(self.url("turns")), 'aria-checked="false"')  # a new login starts as master


class AccessTests(DemoData):
    def test_admin_roles_have_different_permissions(self):
        """«Reglas» (nerea) edits the rules catalog; «Campañas» (mikel) edits the campaigns
        and only views the catalog (migration 0018)."""
        rules_add, campaign_add = reverse("admin:CampaignManager_ability_add"), reverse("admin:CampaignManager_campaign_add")
        rules_list = reverse("admin:CampaignManager_ability_changelist")
        self.client.force_login(User.objects.get(username="nerea"))
        self.assertEqual(self.client.get(rules_add).status_code, 200)
        self.assertEqual(self.client.get(campaign_add).status_code, 403)
        self.client.force_login(User.objects.get(username="mikel"))
        self.assertEqual(self.client.get(campaign_add).status_code, 200)
        self.assertEqual(self.client.get(rules_list).status_code, 200)
        self.assertEqual(self.client.get(rules_add).status_code, 403)

    def test_everything_needs_a_login(self):
        for url in (self.url("home"), self.url("characters"), reverse("index"), reverse("character_list")):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 302, url)
            self.assertIn(reverse("login"), response["Location"])

    def test_other_campaigns_are_404(self):
        outsider = Campaign.objects.exclude(masters=self.lucia).exclude(players=self.lucia).first()
        self.assertEqual(self.player().get(reverse("home", args=[outsider.pk])).status_code, 404)

    def test_players_only_change_their_own_characters(self):
        brom = Character.objects.get(name="Brom")
        before = brom.temp_hp
        response = self.player().post(self.url("sheet_action", brom.pk), {"accion": "vida_menos"}, **AJAX)
        self.assertEqual(response.status_code, 403)
        brom.refresh_from_db()
        self.assertEqual(brom.temp_hp, before)

    def test_players_cannot_open_npc_sheets(self):
        npc = Character.objects.filter(campaigns=self.corona, is_npc=True).first()
        self.assertEqual(self.player().get(self.url("sheet", npc.pk)).status_code, 404)

    def test_master_only_actions_are_403_for_players(self):
        client = self.player()
        self.assertEqual(client.post(self.url("turns_action"), {"accion": "siguiente"}, **AJAX).status_code, 403)
        self.assertEqual(client.get(self.url("diary_quest_new")).status_code, 403)


class SheetTests(DemoData):
    def test_hit_points_stay_between_death_and_maximum(self):
        aria = Character.objects.get(name="Aria")
        client = self.player()
        url = self.url("sheet_action", aria.pk)
        client.post(url, {"accion": "curar", "cantidad": "999"}, **AJAX)
        aria.refresh_from_db()
        self.assertEqual(aria.temp_hp, aria.hp)
        client.post(url, {"accion": "dano", "cantidad": "999"}, **AJAX)
        aria.refresh_from_db()
        self.assertEqual((aria.temp_hp, aria.dead), (rules.death_hp(aria.hp), True))

    def test_casting_with_a_level_n_slot_costs_n_magic_points(self):
        aria = Character.objects.get(name="Aria")
        spell = aria.spells.filter(level=3).first()
        before = aria.magic_points
        self.player().post(self.url("sheet_action", aria.pk), {"accion": "lanzar", "conjuro": spell.pk, "espacio": "3"}, **AJAX)
        aria.refresh_from_db()
        self.assertEqual(aria.magic_points, before - 3)

    def test_without_javascript_the_form_redirects_back(self):
        aria = Character.objects.get(name="Aria")
        response = self.player().post(self.url("sheet_action", aria.pk), {"accion": "vida_menos", "tab": "inv"})
        self.assertRedirects(response, self.url("sheet", aria.pk) + "?tab=inv")


class TurnsTests(DemoData):
    def test_closing_a_round_ticks_cooldowns_and_effects(self):
        from .models import ActiveEffect, Effect
        Encounter.objects.filter(campaign=self.corona, active=True).update(by_sides=False)  # one by one (SRD)
        encounter = Encounter.objects.get(campaign=self.corona, active=True)
        brom = Character.objects.get(name="Brom")
        effect = ActiveEffect.objects.create(character=brom, effect=Effect.objects.first(), remaining_turns=1)
        ability = brom.characterability_set.filter(cooldown_rounds__isnull=False).first()
        ability.cooldown_left = 2
        ability.save()
        self.client.force_login(self.carlos)
        for _ in range(encounter.combatants.count() - encounter.turn_index):
            self.client.post(self.url("turns_action"), {"accion": "siguiente"}, **AJAX)
        encounter.refresh_from_db()
        self.assertEqual((encounter.round, encounter.turn_index), (3, 0))
        self.assertFalse(ActiveEffect.objects.filter(pk=effect.pk).exists())
        ability.refresh_from_db()
        self.assertEqual(ability.cooldown_left, 1)


class RouteTests(DemoData):
    """The way followed between two stops: waypoints the master draws, and an arrow to each stop."""

    def setUp(self):
        self.moves = list(PartyMove.objects.filter(map__campaign=self.corona).select_related("location", "map"))
        self.move = self.moves[1]  # the stretch from the first stop to the second
        self.start, self.end = self.moves[0].location, self.move.location

    def save_path(self, user, puntos):
        self.client.force_login(user)
        return self.client.post(self.url("map_move_path", self.move.pk), {"puntos": puntos}, **AJAX)

    def test_every_stretch_has_a_line_and_an_arrow_to_its_stop(self):
        page = self.player().get(self.url("map") + f"?mapa={self.move.map_id}").content.decode()
        self.assertEqual(page.count("<polyline"), len(self.moves) - 1)
        self.assertIn(f'data-flecha="{self.move.pk}" style="left:{self.end.x:g}%;top:{self.end.y:g}%', page)

    def test_the_master_draws_the_way_between_two_stops(self):
        response = self.save_path(self.carlos, "10,20 30.556,40")
        self.assertEqual(response.json()["error"], False)
        self.move.refresh_from_db()
        self.assertEqual(self.move.path, [[10, 20], [30.56, 40]])
        page = self.player().get(self.url("map") + f"?mapa={self.move.map_id}").content.decode()
        self.assertIn(f'points="{self.start.x:g},{self.start.y:g} 10,20 30.56,40 {self.end.x:g},{self.end.y:g}"', page)
        # The arrow points along the last part: from the last waypoint to the stop.
        self.assertIn(f"--dx:{round(self.end.x - 30.56, 2):g};--dy:{round(self.end.y - 40, 2):g}", page)

    def test_an_empty_way_is_a_straight_line_again(self):
        self.move.path = [[10, 20]]
        self.move.save()
        self.save_path(self.carlos, "")
        self.move.refresh_from_db()
        self.assertEqual(self.move.path, [])

    def test_players_cannot_draw_the_way(self):
        self.assertEqual(self.save_path(self.lucia, "10,20").status_code, 403)
        self.move.refresh_from_db()
        self.assertEqual(self.move.path, [])

    def test_points_outside_the_map_are_refused(self):
        for bad in ("10,abc", "150,20", "10", "nan,5"):
            self.assertEqual(self.save_path(self.carlos, bad).status_code, 400, bad)
        self.move.refresh_from_db()
        self.assertEqual(self.move.path, [])

    def test_only_the_master_gets_the_route_editor(self):
        url = self.url("map") + f"?mapa={self.move.map_id}&recorrido=1"
        self.assertNotContains(self.player().get(url), "data-guardar")
        self.client.force_login(self.carlos)
        self.assertContains(self.client.get(url), self.url("map_move_path", self.move.pk))


class BigBoardTests(DemoData):
    """The board is three times bigger each way and is seen through a zoomable window."""

    def add_note(self, **position):
        self.player().post(self.url("diary_card_add"), {"title": "Pista nueva", **position}, **AJAX)
        return BoardCard.objects.get(campaign=self.corona, title="Pista nueva")

    def test_a_new_note_goes_where_the_window_is_looking(self):
        card = self.add_note(x="2600", y="1500")
        self.assertEqual((card.x, card.y), (2600, 1500))

    def test_a_new_note_stays_on_the_board(self):
        card = self.add_note(x="99999", y="-50")
        self.assertEqual((card.x, card.y), (3300 - 200, 0))

    def test_without_a_position_the_note_goes_near_the_middle(self):
        card = self.add_note()
        self.assertTrue(1300 < card.x < 1800 and 700 < card.y < 1100, (card.x, card.y))

    def test_notes_can_be_moved_anywhere_on_the_big_board(self):
        card = self.add_note()
        self.client.post(self.url("diary_card_action", card.pk), {"accion": "mover", "x": "3000", "y": "1750"}, **AJAX)
        card.refresh_from_db()
        self.assertEqual((card.x, card.y), (3000, 1750))

    def test_the_board_window_is_zoomable(self):
        page = self.player().get(self.url("diary_board")).content.decode()
        self.assertIn(f'data-zoom="pizarra-{self.corona.pk}"', page)
        self.assertIn('data-ancho="3300" data-alto="1920"', page)


class UniqueSkillChangeTests(RulesData):
    """After approval the master can rewrite the unique skill or take it away; before it,
    the player can withdraw the proposal."""

    def act(self, user, character, **data):
        self.client.force_login(user)
        return self.client.post(reverse("sheet_action", args=[self.campaign.pk, character.pk]), data, **AJAX)

    def approved(self):
        brom = self.character(campaigns=[self.campaign])
        self.act(self.master, brom, accion="unica_proponer", name="Puño de piedra", description="Rompe muros.")
        return brom, UniqueSkill.objects.get(character=brom)

    def test_the_master_rewrites_it_and_it_stays_the_same_ability(self):
        brom, skill = self.approved()
        self.act(self.master, brom, accion="unica_editar", name="Puño de hierro", description="Rompe puertas.", nota="Más corta.")
        skill.refresh_from_db()
        self.assertEqual((skill.name, skill.ability.name, skill.ability.description, skill.master_note),
                         ("Puño de hierro", "Puño de hierro", "Rompe puertas.", "Más corta."))
        self.assertEqual(list(brom.abilities.all()), [skill.ability])

    def test_the_master_takes_it_away_and_the_player_can_propose_another(self):
        brom, skill = self.approved()
        self.act(self.master, brom, accion="unica_quitar")
        self.assertFalse(UniqueSkill.objects.filter(character=brom).exists())
        self.assertFalse(Ability.objects.filter(pk=skill.ability_id).exists())
        self.assertFalse(brom.abilities.exists())
        self.act(self.player, brom, accion="unica_proponer", name="Otra", description="Otra cosa.")
        self.assertEqual(UniqueSkill.objects.get(character=brom).status, UniqueSkill.Status.PENDIENTE)

    def test_players_cannot_change_an_approved_one(self):
        brom, skill = self.approved()
        self.assertEqual(self.act(self.player, brom, accion="unica_editar", name="Dios", description="Todo.").status_code, 403)
        self.assertEqual(self.act(self.player, brom, accion="unica_quitar").status_code, 403)
        self.assertTrue(self.act(self.player, brom, accion="unica_retirar").json()["error"])
        skill.refresh_from_db()
        self.assertEqual(skill.ability.name, "Puño de piedra")

    def test_the_player_withdraws_a_proposal(self):
        brom = self.character(campaigns=[self.campaign])
        self.act(self.player, brom, accion="unica_proponer", name="Inmortal", description="No puede morir.")
        self.act(self.player, brom, accion="unica_retirar")
        self.assertFalse(UniqueSkill.objects.filter(character=brom).exists())


class KnockdownAndDeathTests(RulesData):
    """House rule: at 0 hit points a character is knocked down; it dies at minus half its
    maximum, or when it is knocked down a second time in the same fight."""

    def setUp(self):
        self.brom = self.character(campaigns=[self.campaign], hp=20, temp_hp=20)  # dies at -10

    def act(self, user=None, **data):
        self.client.force_login(user or self.player)
        response = self.client.post(reverse("sheet_action", args=[self.campaign.pk, self.brom.pk]), data, **AJAX)
        self.brom.refresh_from_db()
        return response

    def hit(self, amount, user=None):
        return self.act(user, accion="dano", cantidad=str(amount))

    def test_death_hp_is_minus_half_the_maximum(self):
        self.assertEqual((rules.death_hp(90), rules.death_hp(45), rules.death_hp(20)), (-45, -23, -10))

    def test_at_zero_it_is_knocked_down_not_dead(self):
        msg = self.hit(20).json()["msg"]
        self.assertEqual((self.brom.temp_hp, self.brom.knocked_down, self.brom.dead), (0, True, False))
        self.assertIn("derribado", msg)
        self.assertContains(self.client.get(reverse("sheet", args=[self.campaign.pk, self.brom.pk])), "Muere si llega a -10 de vida")

    def test_it_dies_at_minus_half_its_maximum(self):
        self.hit(29)
        self.assertEqual((self.brom.temp_hp, self.brom.dead), (-9, False))
        self.hit(1)
        self.assertEqual((self.brom.temp_hp, self.brom.dead), (-10, True))
        self.hit(50)  # dead: nothing changes any more
        self.assertEqual(self.brom.temp_hp, -10)

    def test_a_second_knockdown_in_the_same_fight_kills(self):
        Encounter.objects.create(campaign=self.campaign)
        self.hit(20)
        self.act(accion="curar", cantidad="5")
        self.assertEqual((self.brom.temp_hp, self.brom.dead), (5, False))
        msg = self.hit(5).json()["msg"]
        self.assertTrue(self.brom.dead)
        self.assertIn("segunda vez", msg)

    def test_falls_in_different_fights_do_not_add_up(self):
        first = Encounter.objects.create(campaign=self.campaign)
        self.hit(20)
        self.act(accion="curar", cantidad="5")
        first.active = False
        first.save()
        Encounter.objects.create(campaign=self.campaign)
        self.hit(5)
        self.assertEqual((self.brom.knocked_down, self.brom.dead), (True, False))

    def test_out_of_a_fight_falls_do_not_add_up(self):
        self.hit(20)
        self.act(accion="curar", cantidad="5")
        self.hit(5)
        self.assertEqual((self.brom.knocked_down, self.brom.dead), (True, False))

    def test_only_the_master_revives(self):
        self.hit(30)
        self.assertTrue(self.brom.dead)
        self.assertTrue(self.act(accion="curar", cantidad="10").json()["error"])
        self.assertTrue(self.act(accion="descanso_largo").json()["error"])
        self.assertEqual(self.act(accion="revivir").status_code, 403)
        self.act(self.master, accion="revivir")
        self.assertEqual((self.brom.dead, self.brom.temp_hp), (False, 1))

    def test_the_turns_list_follows_the_same_rule(self):
        encounter = Encounter.objects.create(campaign=self.campaign)
        combatant = Combatant.objects.create(encounter=encounter, character=self.brom)
        self.client.force_login(self.master)
        url = reverse("turns_action", args=[self.campaign.pk])
        self.client.post(url, {"accion": "dano", "cantidad": "20", "combatiente": combatant.pk}, **AJAX)
        self.client.post(url, {"accion": "curar", "cantidad": "3", "combatiente": combatant.pk}, **AJAX)
        self.client.post(url, {"accion": "dano", "cantidad": "3", "combatiente": combatant.pk}, **AJAX)
        self.brom.refresh_from_db()
        self.assertTrue(self.brom.dead)


class DamageThroughArmorTests(RulesData):
    """House rule with game rule 3: True Damage = Damage - AP. The AP stay, unless the hit
    is triturante (AP lost after the damage); penetrante ignores that many AP for the hit."""

    def setUp(self):
        self.brom = self.character(campaigns=[self.campaign], hp=30, temp_hp=30)
        self.carry(self.brom, self.mail, equipped=True)  # max AP 5
        self.brom.temp_ap = 5
        self.brom.save()

    def act(self, **data):
        self.client.force_login(self.player)
        response = self.client.post(reverse("sheet_action", args=[self.campaign.pk, self.brom.pk]), data, **AJAX)
        self.brom.refresh_from_db()
        return response

    def test_the_ap_take_off_part_of_the_damage_and_stay(self):
        msg = self.act(accion="dano", cantidad="12").json()["msg"]
        self.assertEqual((self.brom.temp_hp, self.brom.temp_ap), (23, 5))
        self.assertIn("12 − 5 AP = 7", msg)

    def test_a_hit_smaller_than_the_ap_does_nothing(self):
        self.act(accion="dano", cantidad="4")
        self.assertEqual((self.brom.temp_hp, self.brom.temp_ap), (30, 5))

    def test_penetrante_ignores_ap_for_that_hit(self):
        self.act(accion="dano", cantidad="12", penetrante="2")
        self.assertEqual((self.brom.temp_hp, self.brom.temp_ap), (21, 5))

    def test_triturante_takes_ap_after_the_damage(self):
        self.act(accion="dano", cantidad="12", triturante="3")
        self.assertEqual((self.brom.temp_hp, self.brom.temp_ap), (23, 2))  # the hit met the full 5 AP

    def test_healing_and_the_one_point_buttons_do_not_go_through_ap(self):
        self.act(accion="vida_menos")
        self.assertEqual(self.brom.temp_hp, 29)

    def test_ap_are_added_and_taken_by_amounts_up_to_the_armor_maximum(self):
        self.act(accion="ap_quitar", cantidad="4")
        self.assertEqual(self.brom.temp_ap, 1)
        self.act(accion="ap_sumar", cantidad="10")
        self.assertEqual(self.brom.temp_ap, 5)
        self.act(accion="ap_quitar", cantidad="99")
        self.assertEqual(self.brom.temp_ap, 0)
        self.assertTrue(self.act(accion="ap_sumar", cantidad="").json()["error"])


class MapDeletionTests(DemoData):
    """The master removes a stretch of the route added by mistake, or a whole place,
    which takes with it the stretches that lead to it."""

    def setUp(self):
        self.moves = list(PartyMove.objects.filter(map__campaign=self.corona).select_related("location"))

    def test_removing_a_stretch_joins_the_stops_around_it(self):
        middle = self.moves[1]
        self.client.force_login(self.carlos)
        response = self.client.post(self.url("map_move_delete", middle.pk), **AJAX)
        self.assertIn("quitado del camino", response.json()["msg"])
        self.assertFalse(PartyMove.objects.filter(pk=middle.pk).exists())
        self.assertTrue(MapLocation.objects.filter(pk=middle.location_id).exists())  # the place stays
        page = self.client.get(self.url("map") + f"?mapa={middle.map_id}").content.decode()
        self.assertEqual(page.count("<polyline"), len(self.moves) - 2)

    def test_removing_a_place_removes_the_stretches_that_lead_to_it(self):
        place = self.moves[1].location
        stops = PartyMove.objects.filter(location=place).count()
        page = Page.objects.filter(location=place).first() or Page.objects.create(
            campaign=self.corona, category=Page.Category.LUGAR, title=place.name, location=place, revealed=True)
        self.client.force_login(self.carlos)
        self.client.post(self.url("map_location_action", place.pk), {"accion": "borrar"}, **AJAX)
        self.assertFalse(MapLocation.objects.filter(pk=place.pk).exists())
        self.assertFalse(PartyMove.objects.filter(location_id=place.pk).exists())
        self.assertEqual(PartyMove.objects.filter(map__campaign=self.corona).count(), len(self.moves) - stops)
        page.refresh_from_db()  # its page in the World stays, no longer linked to the map
        self.assertIsNone(page.location_id)

    def test_players_cannot_remove_anything(self):
        client = self.player()
        self.assertEqual(client.post(self.url("map_move_delete", self.moves[1].pk), **AJAX).status_code, 403)
        self.assertEqual(client.post(self.url("map_location_action", self.moves[1].location_id), {"accion": "borrar"}, **AJAX).status_code, 403)
        self.assertEqual(PartyMove.objects.filter(map__campaign=self.corona).count(), len(self.moves))


class AdventureTests(DemoData):
    """«Aventuras» (once «Crónicas» and «Misiones»): an adventure is in progress, completed or
    failed, spans from one session to another, has the master's checklist (hidden objectives
    show as «Objetivo oculto» until checked) and appears as a bar on the timeline."""

    def quest(self, title):
        return Quest.objects.get(campaign=self.corona, title=title)

    def master(self):
        self.client.force_login(self.carlos)
        return self.client

    def save(self, quest=None, **fields):
        data = {"title": "La torre", "description": "", "status": "activa", "start_session": "", "end_session": "", "giver": "",
                "objectives-TOTAL_FORMS": "0", "objectives-INITIAL_FORMS": "0", **fields}
        url = self.url("diary_quest_edit", quest.pk) if quest else self.url("diary_quest_new")
        return self.master().post(url, data)

    def session(self, number):
        return Session.objects.get(campaign=self.corona, number=number)

    def test_the_tab_is_called_aventuras_and_misiones_is_part_of_it(self):
        page = self.player().get(self.url("diary")).content.decode()
        self.assertIn(">Aventuras<", page)
        self.assertNotIn("Crónicas", page)
        self.assertNotIn(">Misiones<", page)
        self.assertRedirects(self.player().get(self.url("diary_quests")), self.url("diary"))

    def test_each_adventure_shows_its_span_and_its_sessions(self):
        page = self.player().get(self.url("diary")).content.decode()
        # From this adventure to the next one (finished adventures are folded <details>, not <section>).
        start = page.index('id="aventura-%d"' % self.quest("Saqueadores en el Camino del Faro").pk)
        end = page.find('id="aventura-', start + 1)
        raiders = page[start:end if end != -1 else None]
        self.assertIn("Sesión 2 → 2", raiders)
        self.assertIn('id="sesion-%d"' % self.session(2).pk, raiders)
        self.assertNotIn('id="sesion-%d"' % self.session(3).pk, raiders)
        self.assertIn("Sesión 1 → en curso", page)

    def test_an_adventure_can_start_in_one_session_and_end_in_another(self):
        self.save(title="La torre", status="completada", start_session=self.session(3).pk, end_session=self.session(5).pk)
        tower = self.quest("La torre")
        self.assertEqual((tower.start_session.number, tower.end_session.number, tower.status), (3, 5, "completada"))
        self.assertEqual([n for n in range(1, 7) if tower.covers(n, 6)], [3, 4, 5])

    def test_the_span_must_make_sense(self):
        in_progress = self.save(status="activa", start_session=self.session(3).pk, end_session=self.session(5).pk)
        self.assertContains(in_progress, "Una aventura en curso todavía no ha terminado")
        backwards = self.save(status="fallida", start_session=self.session(5).pk, end_session=self.session(3).pk)
        self.assertContains(backwards, "No puede terminar antes de empezar")
        self.assertFalse(Quest.objects.filter(title="La torre").exists())

    def test_a_hidden_objective_is_revealed_when_checked(self):
        objective = QuestObjective.objects.filter(quest__campaign=self.corona, hidden=True, done=False).first()
        self.assertNotContains(self.player().get(self.url("diary")), objective.text)
        self.master().post(self.url("diary_objective_toggle", objective.pk), **AJAX)
        page = self.player().get(self.url("diary"))
        self.assertContains(page, objective.text)

    def test_the_timeline_shows_the_path_of_adventures(self):
        page = self.player().get(self.url("diary_timeline")).content.decode()
        for quest in self.corona.quests.all():
            self.assertIn(f"#aventura-{quest.pk}", page)
        self.assertIn("tl-aventura activa abierta", page)
        self.assertIn("tl-aventura fallida", page)

    def test_the_timeline_shows_the_missions_and_what_each_event_was_part_of(self):
        arc = Quest.objects.create(campaign=self.corona, title="Arco de prueba", status="terminada",
                                   start_session=self.session(2), end_session=self.session(4))
        mission = Quest.objects.create(campaign=self.corona, title="Misión del puente", status="completada", parent=arc,
                                       start_session=self.session(3), end_session=self.session(3))
        event = TimelineEvent.objects.create(campaign=self.corona, session=self.session(3), title="El puente cae")
        page = self.player().get(self.url("diary_timeline") + f"?evento={event.pk}").content.decode()
        # Under the arcs, a lane of missions; their bars say which arc they belong to.
        self.assertIn(">Misiones<", page)
        self.assertIn("tl-aventura tl-mision completada", page)
        self.assertIn("Arco de prueba › Misión del puente", page)
        # The event's detail says its arc and its mission; the session's label too.
        detail = page[page.index(f'id="detalle-{event.pk}"'):]
        detail = detail[:detail.index("</h2>") + 1500]
        self.assertIn(f"#aventura-{arc.pk}", detail)
        self.assertIn("Misión: Misión del puente", detail)
        self.assertIn("· Arco de prueba · Misión del puente", page)
        # A hidden mission stays with the master.
        mission.hidden = True
        mission.save()
        self.assertNotIn("Misión del puente", self.player().get(self.url("diary_timeline")).content.decode())
        self.assertIn("Misión del puente", self.master().get(self.url("diary_timeline")).content.decode())

    def test_a_session_has_its_video(self):
        session = self.session(3)
        data = {"number": session.number, "title": session.title, "played_on": "", "world_day": "", "body": session.body,
                "video": "https://www.youtube.com/watch?v=abc", "xp_awarded": 0, "loot": "", "master_notes": "", "published": "on"}
        self.master().post(self.url("diary_session_edit", session.pk), data)
        session.refresh_from_db()
        self.assertEqual(session.video, "https://www.youtube.com/watch?v=abc")
        self.assertContains(self.player().get(self.url("diary")), 'href="https://www.youtube.com/watch?v=abc" target="_blank"')
        data["video"] = "no es un enlace"
        self.assertContains(self.master().post(self.url("diary_session_edit", session.pk), data), "URL")

    def test_the_timeline_of_one_adventure(self):
        raiders = self.quest("Saqueadores en el Camino del Faro")
        page = self.player().get(self.url("diary_timeline") + f"?aventura={raiders.pk}").content.decode()
        self.assertIn("S2 · ", page)
        self.assertNotIn("S5 · ", page)
        self.assertIn(f"#aventura-{raiders.pk}", page)
        self.assertNotIn(f"#aventura-{self.quest('La Corona de Ceniza').pk}", page)

    def test_players_do_not_see_unpublished_sessions_of_an_adventure(self):
        last = self.session(6)
        last.published = False
        last.save()
        page = self.player().get(self.url("diary")).content.decode()
        self.assertNotIn(f'id="sesion-{last.pk}"', page)
        self.assertNotIn("S6 · ", self.player().get(self.url("diary_timeline")).content.decode())


def png_upload(name="foto.png"):
    """A small real PNG, as a browser would upload it."""
    import io
    from django.core.files.uploadedfile import SimpleUploadedFile
    from PIL import Image
    buffer = io.BytesIO()
    Image.new("RGB", (40, 50), "#884422").save(buffer, "PNG")
    return SimpleUploadedFile(name, buffer.getvalue(), content_type="image/png")


class ObjectiveEditorTests(DemoData):
    """The adventure form has one «new objective» box that the page turns into as many
    objectives as the master adds; new ones go at the end and the card shows the progress."""

    def post(self, url, objectives, initial=0, **fields):
        data = {"title": "La torre", "description": "", "status": "activa", "start_session": "", "end_session": "",
                "giver": "", "objectives-TOTAL_FORMS": str(len(objectives)), "objectives-INITIAL_FORMS": str(initial)}
        for i, row in enumerate(objectives):
            for key, value in row.items():
                data[f"objectives-{i}-{key}"] = value
        data.update(fields)
        self.client.force_login(self.carlos)
        return self.client.post(url, data)

    def test_the_form_has_a_single_new_objective_box(self):
        self.client.force_login(self.carlos)
        page = self.client.get(self.url("diary_quest_new")).content.decode()
        self.assertIn('name="objectives-TOTAL_FORMS" value="1"', page)
        self.assertIn("data-anadir-objetivo", page)
        self.assertIn('id="objetivo-plantilla"', page)

    def test_many_objectives_are_saved_at_once_in_the_order_they_were_added(self):
        rows = [{"text": f"Paso {n}"} for n in range(1, 8)] + [{"text": ""}]  # 7 added, then the empty box
        rows[2]["hidden"] = "on"
        self.post(self.url("diary_quest_new"), rows)
        quest = Quest.objects.get(campaign=self.corona, title="La torre")
        self.assertEqual([o.text for o in quest.objectives.all()], [f"Paso {n}" for n in range(1, 8)])
        self.assertEqual([o.order for o in quest.objectives.all()], list(range(7)))
        self.assertTrue(quest.objectives.get(text="Paso 3").hidden)

    def test_editing_adds_at_the_end_and_removes(self):
        self.post(self.url("diary_quest_new"), [{"text": "Uno"}, {"text": "Dos"}, {"text": ""}])
        quest = Quest.objects.get(campaign=self.corona, title="La torre")
        one, two = quest.objectives.all()
        rows = [{"id": one.pk, "text": "Uno", "done": "on"}, {"id": two.pk, "text": "Dos", "DELETE": "on"},
                {"text": "Tres"}, {"text": "Cuatro"}, {"text": ""}]
        self.post(self.url("diary_quest_edit", quest.pk), rows, initial=2)
        self.assertEqual([(o.text, o.done) for o in quest.objectives.all()], [("Uno", True), ("Tres", False), ("Cuatro", False)])
        self.assertEqual(quest.objectives.get(text="Cuatro").order, quest.objectives.get(text="Tres").order + 1)

    def test_the_card_shows_the_progress(self):
        quest = Quest.objects.get(campaign=self.corona, title="La Corona de Ceniza")
        done, total = quest.objectives.filter(done=True).count(), quest.objectives.count()
        page = self.player().get(self.url("diary")).content.decode()
        card = page[page.index(f'id="mision-{quest.pk}"'):]
        self.assertIn(f"<b>{done} / {total}</b>", card[:card.index("</article>")])
        self.assertIn(f"width:{round(100 * done / total)}%", card[:card.index("</article>")])


@almacen_temporal()
class PersonCardTests(DemoData):
    """The board also has person cards: with a photo, and a red cross once dealt with."""
    PHOTO = "https://ejemplo.org/encapuchado.jpg"

    def add(self, user=None, **data):
        self.client.force_login(user or self.lucia)
        self.client.post(self.url("diary_card_add"), {"title": "El encapuchado", "kind": "persona", **data})
        return BoardCard.objects.get(campaign=self.corona, title="El encapuchado")

    def test_a_person_card_with_a_photo(self):
        card = self.add(image=self.PHOTO)
        self.assertTrue(card.is_person)
        self.assertEqual(card.image, self.PHOTO)
        page = self.player().get(self.url("diary_board")).content.decode()
        self.assertIn("nota persona", page)
        self.assertIn(f'src="{self.PHOTO}" referrerpolicy="no-referrer"', page)

    def test_a_photo_uploaded_to_the_store(self):
        """What the picker does: the file goes to the image store as it is, and the card keeps its URL."""
        self.client.force_login(self.lucia)
        upload = self.client.post("/almacen/subir/", {"archivo": png_upload("encapuchado.png")})
        self.assertEqual(upload.status_code, 201)
        url = upload.json()["url"]
        card = self.add(image=url)
        self.assertEqual(card.image, url)
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertIn(id_de_url(url), ids_en_uso())  # in use: the store's cleaning keeps it

    def test_clues_do_not_keep_a_photo(self):
        card = self.add(kind="pista", image=self.PHOTO)
        self.assertEqual((card.kind, card.image), ("pista", ""))

    def test_a_local_path_is_not_a_photo(self):
        self.client.force_login(self.lucia)
        response = self.client.post(self.url("diary_card_add"), {"title": "El encapuchado", "kind": "persona",
                                                                 "image": "C:/Users/lucia/foto.png"}, **AJAX)
        self.assertTrue(response.json()["error"])
        self.assertFalse(BoardCard.objects.filter(campaign=self.corona, title="El encapuchado").exists())

    def test_crossing_out_a_person_and_back(self):
        card = self.add()
        url = self.url("diary_card_action", card.pk)
        self.client.post(url, {"accion": "tachar"}, **AJAX)
        card.refresh_from_db()
        self.assertTrue(card.crossed)
        self.assertIn('class="tachon"', self.player().get(self.url("diary_board")).content.decode())
        self.client.post(url, {"accion": "tachar"}, **AJAX)
        card.refresh_from_db()
        self.assertFalse(card.crossed)

    def test_changing_and_removing_the_photo(self):
        card = self.add()
        url = self.url("diary_card_action", card.pk)
        self.client.post(url, {"accion": "foto", "foto": "https://ejemplo.org/otra.png"}, **AJAX)
        card.refresh_from_db()
        self.assertEqual(card.image, "https://ejemplo.org/otra.png")
        response = self.client.post(url, {"accion": "foto", "foto": "javascript:alert(1)"}, **AJAX)
        self.assertTrue(response.json()["error"])
        card.refresh_from_db()
        self.assertEqual(card.image, "https://ejemplo.org/otra.png")
        self.client.post(url, {"accion": "foto_quitar"}, **AJAX)
        card.refresh_from_db()
        self.assertEqual(card.image, "")

    def test_clues_cannot_be_crossed_out(self):
        self.client.force_login(self.lucia)
        clue = BoardCard.objects.filter(campaign=self.corona, kind="pista", classified=False).first()
        response = self.client.post(self.url("diary_card_action", clue.pk), {"accion": "tachar"}, **AJAX)
        self.assertTrue(response.json()["error"])

    def test_a_classified_person_shows_nothing_to_players(self):
        card = self.add(user=self.carlos, image=self.PHOTO, classified="on")
        card.crossed = True
        card.save()
        page = self.player().get(self.url("diary_board")).content.decode()
        self.assertNotIn(card.image, page)
        self.assertNotIn("El encapuchado", page)
        self.assertNotIn('class="tachon"', page)
        self.assertEqual(self.client.post(self.url("diary_card_action", card.pk), {"accion": "tachar"}, **AJAX).status_code, 403)


class FullScreenTests(DemoData):
    """The map and the board windows can go full screen, with a clear way out."""

    def test_both_windows_offer_full_screen_and_a_way_out(self):
        board = self.player().get(self.url("diary_board")).content.decode()
        self.assertIn('data-zoom-accion="pantalla"', board)
        self.assertIn('data-zoom-accion="salir"', board)
        corona_map = self.corona.maps.exclude(image="").first()
        if corona_map is not None:  # the zoom (and full screen) needs the map's image
            page = self.player().get(self.url("map") + f"?mapa={corona_map.pk}").content.decode()
            self.assertIn('data-zoom-accion="pantalla"', page)


class SheetViewTests(DemoData):
    """«Vista web» / «Vista ficha»: the choice is kept on the user, both views share the same
    actions and permissions, and the sheet's fingerprint lets tablets refresh it."""

    def choose(self, view, character=None, user=None):
        self.client.force_login(user or self.lucia)
        character = character or Character.objects.get(name="Aria")
        return self.client.post(self.url("sheet_view", character.pk), {"vista": view, "tab": "res"}, **AJAX)

    def test_the_choice_is_kept_on_the_user_for_every_sheet(self):
        response = self.choose("ficha")
        self.assertIn('class="hoja-vista"', response.json()["html"])
        self.lucia.refresh_from_db()
        self.assertEqual(self.lucia.sheet_view, "ficha")
        # Another sheet (and a full page load) opens in the same view.
        brom = Character.objects.get(name="Brom")
        self.assertContains(self.client.get(self.url("sheet", brom.pk)), 'class="hoja-vista"')
        self.choose("web")
        self.assertNotContains(self.client.get(self.url("sheet", brom.pk)), 'class="hoja-vista"')

    def test_an_unknown_view_is_404(self):
        self.assertEqual(self.choose("pdf").status_code, 404)

    def test_actions_answer_in_the_chosen_view_and_both_show_the_same_values(self):
        aria = Character.objects.get(name="Aria")
        self.choose("ficha")
        response = self.client.post(self.url("sheet_action", aria.pk), {"accion": "vida_menos", "tab": "res"}, **AJAX).json()
        aria.refresh_from_db()
        self.assertIn('class="hoja-vista"', response["html"])
        self.assertIn(f'data-valor="vida">{aria.temp_hp}<', response["html"])
        self.assertTrue(response["version"])
        self.choose("web")
        self.assertContains(self.client.get(self.url("sheet", aria.pk)), f'data-valor="vida">{aria.temp_hp}<')

    def test_the_paper_sheet_has_its_sections(self):
        self.choose("ficha")
        page = self.client.get(self.url("sheet", Character.objects.get(name="Aria").pk)).content.decode()
        for text in ("Ficha de personaje", "Juego de manos", "Trato con animales", "Tiradas de salvación", "Inventario",
                     "Ataques", "Afinidad NPC", "Apuntes", "Habilidades", "Habilidad única", "hoja-magia"):
            self.assertIn(text, page)

    def test_someone_elses_sheet_is_read_only_in_the_paper_view_too(self):
        brom = Character.objects.get(name="Brom")
        self.assertEqual(self.choose("ficha", brom).status_code, 200)  # choosing how to see it is allowed
        page = self.client.get(self.url("sheet", brom.pk)).content.decode()
        self.assertIn('class="hoja-fs hoja-columna" disabled', page)
        self.assertNotIn("descanso_largo", page)
        for action in ("vida_menos", "ap_mas", "insp_dar", "magia_gastar", "notas"):
            response = self.client.post(self.url("sheet_action", brom.pk), {"accion": action}, **AJAX)
            self.assertEqual(response.status_code, 403, action)

    def test_players_cannot_open_npc_sheets_through_the_view_switch(self):
        npc = Character.objects.filter(campaigns=self.corona, is_npc=True).first()
        self.assertEqual(self.choose("ficha", npc).status_code, 404)

    def test_the_fingerprint_changes_only_when_the_sheet_changes(self):
        aria = Character.objects.get(name="Aria")
        self.choose("ficha")
        url = self.url("sheet", aria.pk)
        first = self.client.get(url, **AJAX).json()["version"]
        self.assertEqual(self.client.get(url, **AJAX).json()["version"], first)
        # The master changes her hit points from Turns: the tablet's next refresh sees it.
        Character.objects.filter(pk=aria.pk).update(temp_hp=aria.temp_hp - 1)
        self.assertNotEqual(self.client.get(url, **AJAX).json()["version"], first)


class NpcCreatorTests(DemoData):
    """A master makes an NPC with the same creator: no player, free scores, own hit points.
    It lands in the campaign as a template that can be copied."""

    def walk(self, client, name, steps):
        url = self.url(name)
        for step, data in steps:
            response = client.post(url, {"paso": step, "ir": "siguiente", **data})
            self.assertEqual(response.status_code, 302, (step, getattr(response, "context", None) and response.context["form"].errors))
        return client.post(url, {"paso": rules_last_step(), "ir": "enviar"})

    def steps(self, scores, **identity):
        race = Race.objects.filter(subraces__isnull=True).order_by("name").first()
        char_class = CharacterClass.objects.order_by("name").first()
        return [(0, {"race": race.pk}), (1, {"char_class": char_class.pk}), (2, scores),
                (3, {"name": "Guardia de la torre", **identity}), (4, {}), (5, {})]

    def test_the_master_creates_an_npc(self):
        scores = {"method": "libre", "strength": 18, "dexterity": 12, "constitution": 16,
                  "intelligence": 6, "wisdom": 9, "charisma": 4}
        self.client.force_login(self.carlos)
        response = self.walk(self.client, "npc_creator", self.steps(scores, hp="120"))
        self.assertRedirects(response, self.url("characters"), fetch_redirect_response=False)
        npc = Character.objects.get(name="Guardia de la torre")
        self.assertEqual((npc.is_npc, npc.player, npc.status, npc.hp, npc.temp_hp, npc.strength, npc.charisma),
                         (True, None, Character.Status.APROBADO, 120, 120, 18, 4))
        self.assertTrue(npc.campaigns.filter(pk=self.corona.pk).exists())
        self.assertIsNone(npc.template)
        page = self.client.get(self.url("characters")).content.decode()
        self.assertIn("Guardia de la torre", page)
        self.assertIn(reverse("character_copy", args=[self.corona.pk, npc.pk]), page)  # it can be copied

    def test_players_cannot_create_npcs_nor_use_free_scores(self):
        client = self.player()
        self.assertEqual(client.get(self.url("npc_creator")).status_code, 403)
        self.assertNotContains(client.get(self.url("characters")), self.url("npc_creator"))
        scores = {"method": "libre", "strength": 18, "dexterity": 18, "constitution": 18,
                  "intelligence": 18, "wisdom": 18, "charisma": 18}
        client.post(self.url("creator"), {"paso": 0, "ir": "siguiente", "race": Race.objects.filter(subraces__isnull=True).first().pk})
        response = client.post(self.url("creator"), {"paso": 2, "ir": "siguiente", **scores})
        self.assertEqual(response.status_code, 200)  # refused: «libre» is not a choice for players
        self.assertTrue(response.context["form"].errors)


def rules_last_step():
    from .views_characters import LAST_STEP
    return LAST_STEP


class OtherAnswerTests(DemoData):
    """Every creator and editor leaves room for an answer not in the lists: «Otra raza», «Otro linaje», «Otra clase»,
    «Otra subclase», with a name or «Por concretar»; and the creator lets a subclass be chosen already. What a player
    writes is kept out of the other players' catalog lists, but not out of their own sheet's links."""
    SCORES = {"method": "estandar", "strength": 15, "dexterity": 14, "constitution": 13, "intelligence": 12, "wisdom": 10,
              "charisma": 8}

    def walk(self, steps, name="Nadie"):
        url = self.url("creator")
        for step, data in [*steps, (2, self.SCORES), (3, {"name": name}), (4, {}), (5, {})]:
            response = self.client.post(url, {"paso": step, "ir": "siguiente", **data})
            self.assertEqual(response.status_code, 302, (step, getattr(response, "context", None) and response.context["form"].errors))
        self.client.post(url, {"paso": rules_last_step(), "ir": "enviar"})
        return Character.objects.get(name=name)

    def test_a_player_leaves_the_race_for_later_and_chooses_a_subclass(self):
        self.player()
        page = self.client.get(self.url("creator") + "?paso=1").content.decode()
        self.assertIn('value="otra"', page)
        wizard = CharacterClass.objects.filter(subclasses__isnull=False, bespoke=False).order_by("name").first()
        subclass = wizard.subclasses.order_by("name").first()
        self.assertIn(f'name="subclass" value="{subclass.pk}"', page)
        hero = self.walk([(0, {"race": "otra", "race_name": ""}), (1, {"char_class": wizard.pk, "subclass": subclass.pk})], "Nadie")
        self.assertEqual((hero.race.name, hero.race.bespoke, hero.char_class, hero.subclass, hero.status),
                         ("Por concretar", True, wizard, subclass, Character.Status.PENDIENTE))

    def test_a_player_writes_a_class_a_subclass_and_a_lineage(self):
        self.player()
        race = Race.objects.filter(subraces__isnull=False, bespoke=False).order_by("name").first()
        hero = self.walk([(0, {"race": race.pk, "subrace": "otra", "subrace_name": "Del norte"}),
                          (1, {"char_class": "otra", "class_name": "Danzarín de sombras", "class_magic": "media",
                               "subclass": "otra", "subclass_name": "Velo"})], "Sombra")
        self.assertEqual((hero.race, hero.subrace.name, hero.subrace.race, hero.subrace.bespoke), (race, "Del norte", race, True))
        self.assertEqual((hero.char_class.name, hero.char_class.magic, hero.char_class.bespoke), ("Danzarín de sombras", "media", True))
        self.assertEqual((hero.subclass.name, hero.subclass.char_class), ("Velo", hero.char_class))
        # A name of the catalog is the catalog's own.
        hero = self.walk([(0, {"race": "otra", "race_name": race.name.upper()}), (1, {"char_class": "otra", "class_name": ""})], "Otro")
        self.assertEqual((hero.race, hero.char_class.name), (race, "Por concretar"))

    def test_a_race_of_the_list_wins_over_a_name_left_written(self):
        self.player()
        race = Race.objects.filter(subraces__isnull=True, bespoke=False).order_by("name").first()
        char_class = CharacterClass.objects.filter(bespoke=False, aegis_only=False).order_by("name").first()
        hero = self.walk([(0, {"race": race.pk, "race_name": "Olvidada"}), (1, {"char_class": char_class.pk})], "Lista")
        self.assertEqual((hero.race, hero.subclass), (race, None))
        self.assertFalse(Race.objects.filter(name="Olvidada").exists())

    def test_the_catalog_hides_what_others_wrote_but_not_ones_own(self):
        char_class = CharacterClass.objects.filter(bespoke=False).order_by("name").first()
        mine = Subclass.objects.create(char_class=char_class, name="La mía", bespoke=True)
        theirs = Subclass.objects.create(char_class=char_class, name="La del PNJ", bespoke=True)
        hero = Character.objects.filter(player=self.lucia).first()
        Character.objects.filter(pk=hero.pk).update(char_class=char_class, subclass=mine)
        self.player()
        listed = self.client.get(reverse("subclass_list")).content.decode()
        self.assertIn("La mía", listed)
        self.assertNotIn("La del PNJ", listed)
        self.assertEqual(self.client.get(reverse("subclass_detail", args=[theirs.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("subclass_detail", args=[mine.pk])).status_code, 200)
        self.client.force_login(self.carlos)
        self.assertContains(self.client.get(reverse("subclass_list")), "La del PNJ")

    def test_the_master_editor_writes_a_lineage_and_a_subclass(self):
        aria = Character.objects.get(name="Aria")
        self.client.force_login(self.carlos)
        url = self.url("character_edit", aria.pk)
        context = self.client.get(url).context
        form = context["form"]
        data = {name: ("" if value is None else value) for name, value in form.initial.items() if name in form.fields}
        if context["worn_form"] is not None:
            data.update(context["worn_form"].initial)
        data = {k: (v.pk if hasattr(v, "pk") else v) for k, v in data.items()}
        data.update(new_subrace="De la marea", new_subclass="Cronomante")
        data = {k: v for k, v in data.items() if v is not False}
        self.client.post(url, data)
        aria.refresh_from_db()
        self.assertEqual((aria.subrace.name, aria.subrace.race_id, aria.subclass.name, aria.subclass.char_class_id),
                         ("De la marea", aria.race_id, "Cronomante", aria.char_class_id))


class ReviewNoticesTests(DemoData):
    """What a player proposes (a unique skill, a race or class written by hand) reaches the masters as a notice; they
    play with it meanwhile; rejected, the player is told to update the sheet; accepted, the sheet is final."""

    SCORES, walk = OtherAnswerTests.SCORES, OtherAnswerTests.walk

    def notices(self, user):
        return list(Notification.objects.filter(recipient=user, campaign=self.corona).values_list("text", flat=True))

    def test_hand_written_answers_are_reviewed_and_notified(self):
        self.player()
        hero = self.walk([(0, {"race": "otra", "race_name": "Hijo del cielo"}),
                          (1, {"char_class": CharacterClass.objects.filter(bespoke=False, aegis_only=False).first().pk})], "Nube")
        self.assertEqual(hero.answers_review, Character.AnswersReview.PENDIENTE)
        [notice] = self.notices(self.carlos)
        self.assertIn("ha creado a Nube", notice)
        self.assertIn("raza «Hijo del cielo»", notice)
        self.assertEqual(self.notices(self.lucia), [])  # not the one who did it
        sheet = self.client.get(self.url("sheet", hero.pk)).content.decode()
        self.assertIn("Ficha provisional", sheet)
        # The master rejects it: the player is told to update it, and can.
        self.client.force_login(self.carlos)
        self.client.post(self.url("sheet_action", hero.pk), {"accion": "propias_rechazar", "nota": "Mejor un Aasimar."}, **AJAX)
        hero.refresh_from_db()
        self.assertEqual((hero.answers_review, hero.answers_note), (Character.AnswersReview.RECHAZADA, "Mejor un Aasimar."))
        [notice] = self.notices(self.lucia)
        self.assertIn("actualiza la ficha", notice)
        self.assertIn("Mejor un Aasimar.", notice)
        self.player()
        race = Race.objects.filter(subraces__isnull=True, bespoke=False).order_by("name").first()
        response = self.client.post(self.url("character_answers", hero.pk),
                                    {"race": race.pk, "char_class": hero.char_class_id, "subclass": ""})
        self.assertRedirects(response, self.url("sheet", hero.pk), fetch_redirect_response=False)
        hero.refresh_from_db()
        self.assertEqual((hero.race, hero.answers_review), (race, ""))  # from the list: final
        self.assertIn("con las de la lista", self.notices(self.carlos)[0])
        # Final: the player cannot change it any more (the master can, in the sheet editor).
        self.assertRedirects(self.client.get(self.url("character_answers", hero.pk)), self.url("sheet", hero.pk),
                             fetch_redirect_response=False)

    def test_written_again_goes_back_to_the_master_who_accepts_it(self):
        self.player()
        race = Race.objects.filter(subraces__isnull=True, bespoke=False).order_by("name").first()
        hero = self.walk([(0, {"race": race.pk}), (1, {"char_class": "otra", "class_name": "Tejedor"})], "Hilo")
        self.client.post(self.url("character_answers", hero.pk),
                         {"race": race.pk, "char_class": "otra", "class_name": "Tejedor de sueños", "subclass": ""})
        hero.refresh_from_db()
        self.assertEqual((hero.char_class.name, hero.answers_review), ("Tejedor de sueños", Character.AnswersReview.PENDIENTE))
        self.assertIn("clase «Tejedor de sueños»", self.notices(self.carlos)[0])
        self.client.force_login(self.carlos)
        self.client.post(self.url("sheet_action", hero.pk), {"accion": "propias_aceptar"}, **AJAX)
        hero.refresh_from_db()
        self.assertEqual(hero.answers_review, "")
        self.assertIn("la ficha ya es definitiva", self.notices(self.lucia)[0])

    def test_players_neither_review_nor_correct_a_final_sheet(self):
        hero = Character.objects.filter(player=self.lucia, campaigns=self.corona).first()
        self.player()
        self.assertTrue(self.client.post(self.url("sheet_action", hero.pk), {"accion": "propias_aceptar"}, **AJAX).status_code in (403, 400)
                        or self.client.post(self.url("sheet_action", hero.pk), {"accion": "propias_aceptar"}, **AJAX).json().get("error"))
        self.assertRedirects(self.client.get(self.url("character_answers", hero.pk)), self.url("sheet", hero.pk),
                             fetch_redirect_response=False)

    def test_a_unique_skill_proposed_is_usable_and_its_review_notified(self):
        if not self.corona.is_aegis:
            self.skipTest("Las habilidades únicas son de Aegis.")
        hero = Character.objects.filter(player=self.lucia, campaigns=self.corona).first()
        UniqueSkill.objects.filter(character=hero).delete()
        self.player()
        self.client.post(self.url("sheet_action", hero.pk), {"accion": "unica_proponer", "name": "Paso de sombra",
                                                             "description": "Se mueve entre sombras."}, **AJAX)
        self.assertIn("propone habilidad única para", self.notices(self.carlos)[0])
        sheet = self.client.get(self.url("sheet", hero.pk) + "?tab=feats").content.decode()
        self.assertIn("Provisional", sheet)
        self.assertIn("Se mueve entre sombras.", sheet)
        self.client.force_login(self.carlos)
        self.client.post(self.url("sheet_action", hero.pk), {"accion": "unica_rechazar", "nota": "Demasiado fuerte."}, **AJAX)
        self.assertIn("actualiza la ficha", self.notices(self.lucia)[0])
        self.player()
        self.client.post(self.url("sheet_action", hero.pk), {"accion": "unica_proponer", "name": "Paso corto",
                                                             "description": "Se mueve 3 m entre sombras."}, **AJAX)
        self.client.force_login(self.carlos)
        self.client.post(self.url("sheet_action", hero.pk), {"accion": "unica_aprobar", "name": "Paso corto",
                                                             "description": "Se mueve 3 m entre sombras."}, **AJAX)
        self.assertIn("ya es definitiva", self.notices(self.lucia)[0])

    def test_the_bell_lists_notices_and_opening_one_marks_it_read(self):
        notice = Notification.objects.create(campaign=self.corona, recipient=self.lucia, text="Algo para ti",
                                             url=self.url("characters"))
        page = self.player().get(self.url("home")).content.decode()
        self.assertIn("Algo para ti", page)
        self.assertIn("Avisos: 1 sin leer", page)
        self.assertRedirects(self.client.get(reverse("notification_open", args=[notice.pk])), self.url("characters"),
                             fetch_redirect_response=False)
        notice.refresh_from_db()
        self.assertTrue(notice.read)
        self.client.force_login(self.carlos)  # nobody else's
        self.assertEqual(self.client.get(reverse("notification_open", args=[notice.pk])).status_code, 404)
        other = Notification.objects.create(campaign=self.corona, recipient=self.lucia, text="Otro")
        self.player().post(reverse("notifications_read"))
        other.refresh_from_db()
        self.assertTrue(other.read)


class EditorsTests(DemoData):
    """The creators and editors, made easy to use: what the server gives them to show (the ticks and counts of the
    assistant's tabs, the NPC tiers of a campaign, the lineages of each race, one bestiary for a fight, a start for
    each kind of page)."""

    def clone(self, npc, **fields):
        """Another NPC template of the campaign, like `npc` but for `fields`."""
        twin = Character.objects.get(pk=npc.pk)
        twin.pk = twin.id = None
        twin.acts_with = None
        for name, value in fields.items():
            setattr(twin, name, value)
        twin.save()
        twin.campaigns.add(self.corona)
        return twin

    def test_the_assistant_ticks_and_counts_its_tabs(self):
        from .views_setup import STEPS, step_counts
        counts = step_counts(self.corona)
        self.assertEqual(len(counts), len(STEPS))
        self.assertEqual(counts[0], (None, True))  # the campaign exists
        self.assertEqual(counts[1], (self.corona.masters.count() + self.corona.players.count(), True))
        self.assertFalse(counts[-1][1])  # the summary is never «done»
        self.assertEqual(step_counts(None), [(None, False)] * len(STEPS))
        self.client.force_login(self.carlos)
        page = self.client.get(reverse("campaign_setup", args=[self.corona.pk]) + "?paso=1").content.decode()
        # One row per person, «Máster» and «Jugador» as boxes, each ticked as the campaign has it.
        self.assertIn(f'<input type="checkbox" name="masters" value="{self.carlos.pk}" checked>', page)
        self.assertIn(f'<input type="checkbox" name="players" value="{self.lucia.pk}" checked>', page)
        self.assertIn('class="paso-hecho"', page)

    def test_the_npcs_of_a_class_make_its_tier_and_start_a_new_one(self):
        from .views_characters import npc_tiers
        elite = bespoke.char_class("Élite de prueba", "ninguna")
        base = Character.objects.filter(campaigns=self.corona, is_npc=True, template__isnull=True).first()
        for level, hp, ac in [(8, 70, 14), (10, 120, 16), (14, 190, 18)]:
            self.clone(base, name=f"Élite {level}", char_class=elite, level=level, hp=hp, temp_hp=hp, ac=ac)
        tier = npc_tiers(self.corona)[elite.pk]
        self.assertEqual((tier["n"], tier["level"], tier["hp"], tier["ac"]), (3, "8–14", "70–190", "14–18"))
        self.assertEqual(tier["typical"], {"level": 10, "hp": 120, "ac": 16})
        # A new NPC of that class starts as its typical one; its class card shows the tier.
        self.client.force_login(self.carlos)
        url = self.url("npc_creator")
        self.client.post(url, {"paso": 0, "ir": "siguiente", "race": Race.objects.filter(subraces__isnull=True).first().pk})
        self.assertContains(self.client.get(url + "?paso=1"), "Vida 70–190")
        self.client.post(url, {"paso": 1, "ir": "siguiente", "char_class": elite.pk})
        initial = self.client.get(url + "?paso=3").context["form"].initial
        self.assertEqual((initial["level"], initial["hp"], initial["ac"]), (10, 120, 16))

    def test_the_npc_creator_asks_whether_it_is_a_person(self):
        """Game rule 25 from the start: a person of its own (can die, keeps its wounds) or a generic one."""
        self.client.force_login(self.carlos)
        scores = {"method": "libre", **{key: 12 for key in rules.ABILITY_KEYS}}
        self.assertContains(self.client.get(self.url("npc_creator") + "?paso=3"), 'name="unique_person" value="1"')
        NpcCreatorTests.walk(self, self.client, "npc_creator", NpcCreatorTests.steps(self, scores, unique_person="1"))
        self.assertTrue(Character.objects.get(name="Guardia de la torre").unique_person)
        NpcCreatorTests.walk(self, self.client, "npc_creator", NpcCreatorTests.steps(self, scores, name="Bandido de prueba"))
        self.assertFalse(Character.objects.get(name="Bandido de prueba").unique_person)  # generic, unless chosen

    def test_the_characteristics_are_ticked_once_chosen(self):
        from .views_characters import step_done
        draft = {"scores": {key: 10 for key in rules.ABILITY_KEYS}, "method": "libre"}
        self.assertFalse(step_done(draft, npc=True)[2])  # only the start
        self.assertTrue(step_done({**draft, "scores_done": True}, npc=True)[2])

    def test_the_sheet_editor_offers_the_lineages_of_each_race(self):
        aria = Character.objects.get(name="Aria")
        self.client.force_login(self.carlos)
        response = self.client.get(self.url("character_edit", aria.pk))
        page = response.content.decode()
        lineage = Subrace.objects.select_related("race").first()
        self.assertIn('data-segun="race"', page)
        self.assertIn(f'<optgroup label="{lineage.race.name}">', page)
        self.assertIn("Sin linaje", page)
        self.assertNotIn("Select an option", page)
        # The parts of the sheet, an index beside them, and the header that follows the form.
        for part in ("identidad", "campana", "raza", "numeros", "caracteristicas", "equipo"):
            self.assertIn(f'id="parte-{part}"', page)
            self.assertIn(f'href="#parte-{part}"', page)
        self.assertIn("data-cabeza-ficha", page)
        self.assertEqual([s["abbr"] for s in response.context["stats"]], list(rules.ABILITY_ABBR.values()))

    def test_a_fight_has_one_bestiary(self):
        self.client.force_login(self.carlos)
        context = self.client.get(self.url("turns")).context
        if context.get("bestiary") is None:
            self.skipTest("no fight going on in the demo")
        pks = [c.pk for c in context["bestiary"]]
        self.assertEqual(len(pks), len(set(pks)))  # each NPC once, template or not
        templates = {c.pk for c in context["add_templates"]}
        for c in context["bestiary"]:
            self.assertEqual(c.add_as, "plantilla" if c.pk in templates else "personaje")
        # A person already fighting stays in sight, marked and without its button.
        fighting = [c for c in context["bestiary"] if c.fighting]
        page = self.client.get(self.url("turns")).content.decode()
        for c in fighting:
            self.assertFalse(c.generic)
            self.assertNotIn(f'name="{c.add_as}" value="{c.pk}"', page)
        self.assertIn('id="bestiario"', page)

    def test_an_empty_page_offers_a_start_for_its_kind(self):
        from .views_world import OUTLINES, outlines
        self.client.force_login(self.carlos)
        response = self.client.get(self.url("world_new") + "?cat=pnj")
        starts = response.context["outlines"]
        self.assertEqual(set(starts), set(OUTLINES))
        self.assertTrue(starts["pnj"]["body"].startswith("Aspecto:"))
        self.assertIn("\n\nQué quiere:", starts["pnj"]["body"])
        self.assertEqual(outlines()["lugar"]["secret"], "Lo que esconde:")
        page = response.content.decode()
        self.assertIn('id="guiones-pagina"', page)
        self.assertIn("data-borrador-aviso", page)
        self.assertIn("data-guardar", page)


class RouteBetweenSessionsTests(DemoData):
    """The map's slider has two ends: the route from session «desde» to session «hasta»,
    starting where the party was when «desde» began."""

    def md(self, query):
        the_map = Map.objects.filter(campaign=self.corona).order_by("order", "id").first()
        return self.player().get(self.url("map") + f"?mapa={the_map.pk}&{query}").context

    def test_only_the_route_between_two_sessions(self):
        moves = list(PartyMove.objects.filter(map__campaign=self.corona).select_related("session", "location"))
        last = max(m.session.number for m in moves if m.session)
        context = self.md(f"desde={last}&hasta={last}")
        shown = context["md"]["moves"]
        before = [m for m in moves if m.session and m.session.number < last]
        # The last stop before that session, then the stops of that session.
        self.assertEqual(shown[0], before[-1])
        self.assertTrue(all(m.session.number == last for m in shown[1:]))
        self.assertEqual(len(context["md"]["segments"]), len(shown) - 1)
        self.assertEqual((context["since"], context["until"]), (last, last))

    def test_the_whole_route_by_default_and_ends_kept_in_order(self):
        moves = PartyMove.objects.filter(map__campaign=self.corona)
        self.assertEqual(len(self.md("")["md"]["moves"]), moves.count())
        context = self.md("desde=5&hasta=2")
        self.assertEqual((context["since"], context["until"]), (2, 2))
        self.assertIn('name="desde"', self.player().get(self.url("map")).content.decode())


class FoldingTests(DemoData):
    """Adventures that are over are folded two by two; the world menu folds by category."""

    def test_the_adventures_are_a_forum(self):
        # Every adventure: an entry of the list (in course, then the ones over) and its whole text in the panel.
        page = self.player().get(self.url("diary")).content.decode()
        self.assertIn('<div id="foro-aventuras" class="foro" data-foro>', page)
        for quest in Quest.objects.filter(campaign=self.corona, parent__isnull=True, hidden=False):
            self.assertIn(f'data-foro-abre="aventura-{quest.pk}"', page)
            self.assertRegex(page, rf'<section id="aventura-{quest.pk}" class="foro-detalle')
        self.assertLess(page.index("En curso"), page.index('class="foro-panel"'))

    def test_the_world_menu_opens_the_section_being_read(self):
        page = self.player().get(self.url("world") + "?cat=pnj").content.decode()
        sections = re.findall(r'<details class="seccion-arbol"([^>]*)>', page)
        self.assertGreater(len(sections), 1)
        open_ones = [s for s in sections if re.search(r"\bopen\b", s)]
        self.assertEqual(len(open_ones), 1)
        self.assertIn("mundo-{}-pnj".format(self.corona.pk), open_ones[0])
        # While searching, every section with results opens.
        page = self.player().get(self.url("world") + "?q=a").content.decode()
        sections = re.findall(r'<details class="seccion-arbol"([^>]*)>', page)
        self.assertTrue(sections and all(re.search(r"\bopen\b", s) for s in sections))


class FreeNpcTests(DemoData):
    """The NPC creator lets the master choose freely: a new race and class, any level, hit points,
    armor class, a unique weapon and an armor of their own. Players never see those pieces."""

    def post(self, step, **data):
        return self.client.post(self.url("npc_creator"), {"paso": step, "ir": "siguiente", **data})

    def test_an_npc_with_everything_written_by_hand(self):
        self.client.force_login(self.carlos)
        self.post(0, race_name="Inmortal", race_speed=12)
        self.post(1, class_name="Guerrero inmortal", class_magic="ninguna")
        self.post(2, method="libre", strength=24, dexterity=14, constitution=22, intelligence=10, wisdom=12, charisma=8)
        self.post(3, name="Ealoseum", level=19, hp=520, ac=21, portrait="https://ejemplo.org/ealoseum.png")
        self.post(4, weapon_name="Martillo del Inquisidor", weapon_damage="2d10 + 1d6", weapon_extra=4,
                  weapon_stat_bonus="str", weapon_hit_bonus=3, weapon_hit_stat="str", weapon_range=2, weapon_shred=3,
                  weapon_image="https://ejemplo.org/martillo.png",
                  armor_name="Coraza de cazamagos", armor_type="Pesada", armor_ap=11, armor_magic_ap=2,
                  armor_image="https://ejemplo.org/coraza.png")
        self.post(5)
        self.client.post(self.url("npc_creator"), {"paso": 6, "ir": "enviar"})
        npc = Character.objects.get(name="Ealoseum")
        self.assertEqual((npc.race.name, npc.race.speed, npc.race.bespoke), ("Inmortal", 12, True))
        self.assertEqual((npc.char_class.name, npc.char_class.bespoke), ("Guerrero inmortal", True))
        self.assertEqual((npc.level, npc.hp, npc.temp_hp, npc.ac, npc.strength, npc.constitution, npc.can_level_up),
                         (19, 520, 520, 21, 24, 22, False))
        self.assertEqual((npc.max_ap, npc.max_magic_ap, npc.temp_ap), (11, 2, 11))
        weapon = Weapon.objects.get(item__inventory__character=npc)
        attack = weapon.attacks.get()
        self.assertTrue(weapon.equipped and weapon.item.template.bespoke)
        self.assertEqual((weapon.to_hit, attack.damage_text(npc), attack.range), ("3 + str", "2d10 + 1d6 + 11", 2))
        self.assertEqual([(d.type, d.amount) for d in attack.armor_damages.all()], [("shredding", 3)])
        # Its portrait and the pictures of its pieces (the copy it carries too), shown on its sheet.
        self.assertEqual(npc.portrait, "https://ejemplo.org/ealoseum.png")
        self.assertEqual((weapon.item.template.image, weapon.item.image), ("https://ejemplo.org/martillo.png",) * 2)
        self.assertEqual(Armor.objects.get(item__inventory__character=npc).item.image, "https://ejemplo.org/coraza.png")
        self.client.force_login(self.carlos)
        sheet = self.client.get(self.url("sheet", npc.pk) + "?tab=act").content.decode()
        self.assertIn('<span class="miniatura-objeto"><img src="https://ejemplo.org/martillo.png"', sheet)
        # Players do not see the master's pieces in their creator.
        page = self.player().get(self.url("creator") + "?paso=4").content.decode()
        self.assertNotIn("Martillo del Inquisidor", page)
        self.assertNotIn("Inmortal", self.player().get(self.url("creator")).content.decode())
        # Nor in the rules catalog; masters do see them there.
        self.assertNotContains(self.player().get(reverse("race_list")), "Inmortal")
        self.assertNotContains(self.player().get(reverse("item_list")), "Martillo del Inquisidor")
        template = weapon.item.template
        self.assertEqual(self.player().get(reverse("item_detail", args=[template.pk])).status_code, 404)
        self.client.force_login(self.carlos)
        self.assertContains(self.client.get(reverse("race_list")), "Inmortal")

    def test_wrong_dice_are_refused(self):
        self.client.force_login(self.carlos)
        response = self.post(4, weapon_name="Hacha", weapon_damage="dos dados")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "no son dados")

    def test_jumping_to_another_step_keeps_the_portrait(self):
        self.client.force_login(self.carlos)
        url = self.url("npc_creator")
        # A step link of the list on top: what is written is saved, the portrait's URL too.
        self.client.post(url, {"paso": 3, "ir": "paso-6", "name": "Kaledric", "portrait": "https://ejemplo.org/kaledric.png"})
        draft = self.client.session[f"creador-pnj:{self.corona.pk}"]
        self.assertEqual(draft["name"], "Kaledric")
        self.assertEqual(draft["portrait"], "https://ejemplo.org/kaledric.png")
        # With another field wrong, the portrait is kept anyway, and the step shows it in its picker.
        response = self.client.post(url, {"paso": 3, "ir": "siguiente", "name": "", "portrait": "https://ejemplo.org/otra.png"})
        self.assertEqual(self.client.session[f"creador-pnj:{self.corona.pk}"]["portrait"], "https://ejemplo.org/otra.png")
        self.assertContains(response, 'value="https://ejemplo.org/otra.png"')
        self.assertContains(self.client.get(url + "?paso=3"), 'data-valor="https://ejemplo.org/otra.png"')


class MasterEditTests(DemoData):
    """The master changes anything on a sheet, with or without the rules."""

    def edit(self, character, **changes):
        self.client.force_login(self.carlos)
        url = self.url("character_edit", character.pk)
        context = self.client.get(url).context
        form = context["form"]
        data = {name: ("" if value is None else value) for name, value in form.initial.items() if name in form.fields}
        if context["worn_form"] is not None:  # what the browser sends already filled in
            data.update(context["worn_form"].initial)
        data = {k: (v.pk if hasattr(v, "pk") else v) for k, v in data.items()}
        data.update(changes)
        data = {k: v for k, v in data.items() if v is not False}
        return self.client.post(url, data)

    def test_anything_beyond_the_rules(self):
        aria = Character.objects.get(name="Aria")
        response = self.edit(aria, level=17, hp=300, temp_hp=250, strength=28, ac=25, new_race="Owling",
                             new_race_speed=12, weapon_name="Bastón de Sócrates", weapon_damage="3d8",
                             armor_name="Túnica de la academia", armor_type="Ligera", armor_ap=5, armor_magic_ap=6)
        self.assertRedirects(response, self.url("sheet", aria.pk), fetch_redirect_response=False)
        aria.refresh_from_db()
        self.assertEqual((aria.level, aria.hp, aria.temp_hp, aria.strength, aria.ac, aria.race.name, aria.subrace),
                         (17, 300, 250, 28, 25, "Owling", None))
        self.assertEqual((aria.max_ap, aria.max_magic_ap), (5, 6))
        self.assertTrue(Weapon.objects.filter(item__inventory__character=aria, item__name="Bastón de Sócrates").exists())

    def test_the_armor_worn_changes_its_ap(self):
        brom = Character.objects.get(name="Brom")
        self.assertIsNotNone(brom.equipped_armor)
        self.edit(brom, worn_type="Pesada", worn_ap=12, worn_magic_ap=1)
        self.assertEqual((brom.max_ap, brom.max_magic_ap), (12, 1))

    def test_a_pair_that_acts_at_once_goes_both_ways(self):
        first, second = Character.objects.filter(campaigns=self.corona, is_npc=True, template__isnull=True)[:2]
        self.edit(first, acts_with=second.pk)
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual((first.acts_with, second.acts_with), (second, first))
        self.assertContains(self.client.get(self.url("sheet", second.pk)), "Actúa a la vez con")
        # Alone again: the partner stops acting with it too.
        self.edit(first, acts_with="")
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual((first.acts_with, second.acts_with), (None, None))
        # Player characters have no partner to choose.
        self.client.force_login(self.carlos)
        aria = Character.objects.get(name="Aria")
        self.assertNotIn("acts_with", self.client.get(self.url("character_edit", aria.pk)).context["form"].fields)

    def test_data_that_would_break_is_refused(self):
        aria = Character.objects.get(name="Aria")
        other = Subrace.objects.exclude(race=aria.race).first()
        response = self.edit(aria, subrace=other.pk)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "es un linaje de")

    def test_only_masters(self):
        aria = Character.objects.get(name="Aria")
        self.assertEqual(self.player().get(self.url("character_edit", aria.pk)).status_code, 403)
        self.client.force_login(self.carlos)
        self.assertContains(self.client.get(self.url("sheet", aria.pk)), self.url("character_edit", aria.pk))

    def test_the_paper_sheet_shows_the_portrait(self):
        aria = Character.objects.get(name="Aria")
        aria.portrait = "https://ejemplo.org/aria.png"
        aria.save()
        self.client.force_login(self.lucia)
        self.client.post(self.url("sheet_view", aria.pk), {"vista": "ficha"})
        page = self.client.get(self.url("sheet", aria.pk)).content.decode()
        self.assertIn('class="avatar grande hoja-retrato ver-imagen"', page)  # pressed, it shows whole
        self.assertIn(f'<img src="{aria.portrait}" referrerpolicy="no-referrer"', page)
        self.assertIn('data-autoenviar', page)  # its picker saves the portrait as soon as it is uploaded

    def test_the_portrait_from_the_sheet(self):
        aria = Character.objects.get(name="Aria")
        url = self.url("sheet_action", aria.pk)
        self.client.force_login(self.lucia)
        self.client.post(url, {"accion": "retrato", "retrato": "https://ejemplo.org/aria.webp"})
        aria.refresh_from_db()
        self.assertEqual(aria.portrait, "https://ejemplo.org/aria.webp")
        self.client.post(url, {"accion": "retrato", "retrato": "file:///C:/aria.png"})
        aria.refresh_from_db()
        self.assertEqual(aria.portrait, "https://ejemplo.org/aria.webp")  # a local path is refused
        self.client.post(url, {"accion": "retrato", "retrato": ""})
        aria.refresh_from_db()
        self.assertEqual(aria.portrait, "")  # «Quitar» in the picker

    def test_the_master_gives_a_unique_weapon_with_its_picture(self):
        brom = Character.objects.get(name="Brom")
        self.edit(brom, portrait="https://ejemplo.org/brom.png", weapon_name="Hacha de Brom", weapon_damage="1d12",
                  weapon_image="https://ejemplo.org/hacha.png")
        brom.refresh_from_db()
        self.assertEqual(brom.portrait, "https://ejemplo.org/brom.png")
        axe = Item.objects.get(inventory__character=brom, name="Hacha de Brom")
        self.assertEqual((axe.image, axe.template.image), ("https://ejemplo.org/hacha.png",) * 2)
        self.assertContains(self.client.get(reverse("item_detail", args=[axe.pk])),
                            '<img class="objeto-imagen" src="https://ejemplo.org/hacha.png"')


class WorldBranchesTests(DemoData):
    """Pages inside other pages fold in the world menu; the branch being read opens."""

    def test_branches_fold_and_the_one_being_read_opens(self):
        child = next(p for p in Page.objects.filter(campaign=self.corona, revealed=True, parent__revealed=True)
                     if p.category == p.parent.category)
        parent = child.parent
        page = self.player().get(self.url("world_page", child.slug)).content.decode()
        branch = re.search(r'<details class="(?:rama|pais)"([^>]*)>\s*<summary[^>]*>(.*?)</summary>', page, re.S)
        self.assertIsNotNone(branch)
        # A place with places inside may be a country (a supergroup of the places, views_world.place_regions).
        opened = re.findall(r'<details class="(?:rama|pais)" open data-aqui[^>]*data-recordar="mundo-\d+-(?:pais-)?(\d+)"', page)
        self.assertIn(str(parent.pk), opened)


class WorldEditorTests(DemoData):
    """The page editor: a link can show words of its own ([[Page|words]]), the link finder gets every page
    and sheet but the page itself, visibility is saved with the page (its map place follows), a category's
    cards start a new page or edit one, and a page can be deleted, leaving what was inside it loose."""

    def page(self, title):
        return Page.objects.get(campaign=self.corona, title=title)

    def test_a_link_can_show_words_of_its_own(self):
        from .wiki import WikiResolver, mentions, plain
        port = self.page("Puerto Gris")
        text = "Volvieron a [[Puerto Gris|la ciudad]], soñando con [[Santuario hundido|el templo del mar]] y [[Faro|el faro]]."
        master = WikiResolver(self.corona, self.carlos, True).inline(text)
        self.assertIn(self.url("world_page", port.slug), master)
        self.assertIn(">la ciudad</a>", master)
        self.assertIn(">el templo del mar</a>", master)
        self.assertIn("?titulo=Faro", master)  # a page to create, under the name it links to
        self.assertIn(">el faro</a>", master)
        player = WikiResolver(self.corona, self.lucia, False).inline(text)
        self.assertIn(">la ciudad</a>", player)
        self.assertNotIn("Santuario", player)  # a hidden page: its words, no link and no name
        self.assertIn("el templo del mar", player)
        self.assertEqual(plain(text), "Volvieron a la ciudad, soñando con el templo del mar y el faro.")
        self.assertTrue(mentions(text, "puerto gris"))
        self.assertFalse(mentions(text, "la ciudad"))
        # «Aparece en» finds it too.
        Page.objects.filter(pk=self.page("Robleda").pk).update(body="Vende su madera en [[Puerto Gris|la capital]].")
        refs = self.player().get(self.url("world_page", port.slug)).context["refs"]
        self.assertIn("Robleda", [ref["label"] for ref in refs])

    def test_the_editor_offers_what_can_be_linked(self):
        self.assertEqual(self.player().get(self.url("world_new")).status_code, 403)
        self.client.force_login(self.carlos)
        response = self.client.get(self.url("world_edit", self.page("Robleda").slug))
        found = {item["t"]: item for item in response.context["link_index"]}
        self.assertNotIn("Robleda", found)  # not itself
        self.assertEqual((found["Santuario hundido"]["c"], found["Santuario hundido"]["h"]), ("lugar", True))
        party = [c.name for c in self.corona.party]
        self.assertTrue(party)
        self.assertTrue(all(found[name]["c"] == "pj" for name in party))
        self.assertContains(response, 'id="indice-enlaces"')
        self.assertContains(response, "data-enlazar ", count=2)  # the body and the secret
        self.assertEqual([c["radio"].data["value"] for c in response.context["category_radios"]],
                         ["lugar", "pnj", "faccion", "objeto", "historia"])

    def test_visibility_is_saved_with_the_page_and_its_map_place_follows(self):
        sanctuary = self.page("Santuario hundido")
        self.client.force_login(self.carlos)
        fields = {"title": sanctuary.title, "category": "lugar", "parent": sanctuary.parent_id,
                  "location": sanctuary.location_id, "body": sanctuary.body, "secret": sanctuary.secret}
        response = self.client.post(self.url("world_edit", sanctuary.slug), {**fields, "revealed": "on"}, follow=True)
        self.assertContains(response, "Cambios guardados.")
        sanctuary.refresh_from_db()
        self.assertTrue(sanctuary.revealed)
        self.assertEqual(sanctuary.location.status, MapLocation.Status.CONOCIDO)
        self.client.post(self.url("world_edit", sanctuary.slug), fields)  # hidden again
        sanctuary.refresh_from_db()
        self.assertFalse(sanctuary.revealed)
        self.assertEqual(sanctuary.location.status, MapLocation.Status.OCULTO)

    def test_a_new_page_starts_from_its_category(self):
        crown = self.page("La Corona de Ceniza")
        self.client.force_login(self.carlos)
        cards = self.client.get(self.url("world") + "?cat=objeto")
        self.assertContains(cards, self.url("world_new") + "?cat=objeto")
        self.assertContains(cards, self.url("world_edit", crown.slug))
        self.assertEqual(self.client.get(self.url("world_new") + "?cat=objeto").context["form"]["category"].value(), "objeto")
        response = self.client.post(self.url("world_new"), {
            "title": "Llave de hueso", "category": "objeto",
            "body": "Abre la primera puerta de [[Ruinas de Vel-Ithar|las ruinas]]."}, follow=True)
        key = self.page("Llave de hueso")
        self.assertRedirects(response, self.url("world_page", key.slug))
        self.assertContains(response, "Página creada.")
        self.assertContains(response, ">las ruinas</a>")
        self.assertFalse(key.revealed)  # a new page starts hidden from the group
        cards = self.player().get(self.url("world") + "?cat=objeto")
        self.assertNotContains(cards, self.url("world_new"))
        self.assertNotContains(cards, self.url("world_edit", crown.slug))

    def test_deleting_a_page_leaves_what_was_inside_it_loose(self):
        from .wiki import WikiResolver
        sanctuary, ithra = self.page("Santuario hundido"), self.page("Ithra")
        place = sanctuary.location_id
        self.assertEqual(self.player().post(self.url("world_delete", sanctuary.slug)).status_code, 403)
        self.client.force_login(self.carlos)
        shown = self.client.get(self.url("world_page", sanctuary.slug))
        deletion = shown.context["deletion"]
        self.assertEqual((deletion["children"], deletion["on_map"]), (1, True))
        self.assertGreaterEqual(deletion["linked"], 2)  # the ruins' secret and Ithra
        self.assertContains(shown, "Las páginas que tiene dentro (1) quedarán sueltas.")
        self.assertContains(self.client.get(self.url("world_edit", sanctuary.slug)), 'form="borrar-pagina"')
        response = self.client.post(self.url("world_delete", sanctuary.slug), follow=True)
        self.assertRedirects(response, self.url("world") + "?cat=lugar")
        self.assertContains(response, "Página «Santuario hundido» borrada.")
        self.assertFalse(Page.objects.filter(pk=sanctuary.pk).exists())
        ithra.refresh_from_db()
        self.assertIsNone(ithra.parent)
        self.assertTrue(MapLocation.objects.filter(pk=place).exists())
        # Its links keep their words: for the master, a page to create again.
        self.assertIn("?titulo=Santuario+hundido", WikiResolver(self.corona, self.carlos, True).inline(ithra.body))


class MissionTests(DemoData):
    """An adventure is an arc that tells what it is about and holds its missions, folded inside."""

    def setUp(self):
        self.arc = Quest.objects.get(campaign=self.corona, title="La Corona de Ceniza")
        self.mission = Quest.objects.get(campaign=self.corona, title="Saqueadores en el Camino del Faro")
        self.mission.parent = self.arc
        self.mission.save()

    def test_missions_are_told_inside_their_adventure(self):
        page = self.player().get(self.url("diary")).content.decode()
        start = page.index(f'id="aventura-{self.arc.pk}"')
        end = page.index("</section>", start)
        self.assertIn(f'<details id="aventura-{self.mission.pk}" class="mision', page[start:end])
        # Not on its own any more; on the timeline, not among the arcs but in the lane of missions under them.
        self.assertEqual(page.count(f'id="aventura-{self.mission.pk}"'), 1)
        timeline = self.player().get(self.url("diary_timeline")).content.decode()
        self.assertNotIn(f'href="?aventura={self.mission.pk}"', timeline)
        self.assertIn(f'tl-aventura tl-mision {self.mission.status}', timeline)
        self.assertIn(f"{self.arc.title} › {self.mission.title}", timeline)

    def test_a_hidden_adventure_hides_its_missions(self):
        Quest.objects.filter(pk=self.arc.pk).update(hidden=True)
        self.assertNotContains(self.player().get(self.url("diary")), self.mission.title)

    def test_only_one_level(self):
        other = Quest.objects.get(campaign=self.corona, title="Una deuda en los muelles")
        other.parent = self.mission
        with self.assertRaises(ValidationError):
            other.full_clean()
        self.arc.parent = other
        with self.assertRaises(ValidationError):
            self.arc.full_clean()


def as_browser(*forms):
    """What a browser sends for these forms (and formsets) as the page shows them, untouched."""
    data = {}
    for form in forms:
        if form is None:
            continue
        subforms = [form]
        if hasattr(form, "management_form"):
            management = form.management_form
            data.update({management.add_prefix(name): value for name, value in management.initial.items()})
            subforms = form.forms
        for sub in subforms:
            for name in sub.fields:
                value = sub[name].value()
                if value is None or value is False or value == "":  # 0 is a value («XP repartida: 0»)
                    continue
                if value is True:
                    value = "on"
                elif isinstance(value, (list, tuple)) or hasattr(value, "all"):
                    value = [getattr(v, "pk", v) for v in value]
                else:
                    value = getattr(value, "pk", value)
                data[sub.add_prefix(name)] = value
    return data


class CampaignSetupTests(DemoData):
    """A campaign made from the web: the first tab creates it, the others fill it little by little."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.unai = User.objects.get(username="unai")

    def create(self):
        self.client.force_login(self.unai)
        response = self.client.post(reverse("campaign_new"), {
            "name": "Las Islas Rotas", "description": "Un archipiélago tras el fin del mundo.", "start_date": "2026-11-23",
            "ruleset": "aegis", "status": "activa"})
        campaign = Campaign.objects.get(name="Las Islas Rotas")
        self.assertRedirects(response, reverse("campaign_setup", args=[campaign.pk]) + "?paso=1", fetch_redirect_response=False)
        return campaign

    def tab(self, campaign, step, ir="siguiente", **changes):
        """Open a tab, change some fields and press a button, as in the browser."""
        url = reverse("campaign_setup", args=[campaign.pk])
        context = self.client.get(url + f"?paso={step}").context
        data = as_browser(*(context.get(name) for name in ("form", "page_form", "formset")))
        data.update({"paso": step, "ir": ir})
        data.update(changes)
        return self.client.post(url, data)

    def test_anonymous_users_log_in_first(self):
        response = self.client.get(reverse("campaign_new"))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response["Location"])

    def test_create_it_and_fill_it_tab_by_tab(self):
        campaign = self.create()
        self.assertTrue(campaign.is_master(self.unai))
        self.assertEqual((campaign.ruleset, campaign.status), ("aegis", "activa"))
        # La mesa
        self.tab(campaign, 1, masters=[self.unai.pk], players=[self.lucia.pk], notice="Traed dados.")
        campaign.refresh_from_db()
        self.assertEqual((list(campaign.players.all()), campaign.notice), ([self.lucia], "Traed dados."))
        # El mundo
        self.tab(campaign, 2, world_year="año 12 tras la Caída", **{"mundo-title": "El Archipiélago",
                 "mundo-body": "Islas y mar.", "mundo-secret": "El mar está vivo."})
        root = Page.objects.get(campaign=campaign, title="El Archipiélago")
        self.assertEqual((root.category, root.revealed, root.secret), ("lugar", True, "El mar está vivo."))
        # Lugares: one written, two left empty; inside the world by default and hidden until revealed.
        self.tab(campaign, 4, **{"paginas-0-title": "Puerto Sal", "paginas-0-body": "El único puerto libre.",
                                 "paginas-0-secret": "Lo controla el culto."})
        place = Page.objects.get(campaign=campaign, category="lugar", title="Puerto Sal")
        self.assertEqual((place.parent, place.revealed), (root, False))
        self.assertEqual(Page.objects.filter(campaign=campaign, category="lugar").count(), 2)
        # Facciones and PNJ, inside the place.
        self.tab(campaign, 5, **{"paginas-0-title": "El culto de la marea", "paginas-0-parent": place.pk,
                                 "paginas-0-revealed": "on"})
        self.tab(campaign, 6, **{"paginas-0-title": "La capitana Ivo", "paginas-0-secret": "Es del culto."})
        self.assertTrue(Page.objects.filter(campaign=campaign, category="faccion", revealed=True, parent=place).exists())
        self.assertTrue(Page.objects.filter(campaign=campaign, category="pnj", title="La capitana Ivo").exists())
        # Objetos e historias: each entry chooses which.
        self.tab(campaign, 7, **{"paginas-0-title": "El ancla de hueso", "paginas-0-category": "objeto",
                                 "paginas-1-title": "La Caída", "paginas-1-category": "historia"})
        self.assertEqual(set(Page.objects.filter(campaign=campaign, category__in=["objeto", "historia"])
                             .values_list("title", "category")), {("El ancla de hueso", "objeto"), ("La Caída", "historia")})
        # Tramas: an adventure with its objectives, then a mission inside it.
        self.tab(campaign, 8, ir="mas", **{"tramas-0-title": "La marea negra", "tramas-0-description": "El mar sube.",
                                           "tramas-0-objectives": "Llegar a Puerto Sal\nHablar con Ivo",
                                           "tramas-0-hidden_objectives": "Descubrir el culto"})
        adventure = Quest.objects.get(campaign=campaign, title="La marea negra")
        self.assertEqual([(o.text, o.hidden) for o in adventure.objectives.all()],
                         [("Llegar a Puerto Sal", False), ("Hablar con Ivo", False), ("Descubrir el culto", True)])
        self.tab(campaign, 8, **{"tramas-0-title": "El faro apagado", "tramas-0-parent": adventure.pk})
        self.assertEqual(adventure.missions.get().title, "El faro apagado")
        # Primera sesión
        self.tab(campaign, 9, **{"sesion-title": "Naufragio", "sesion-body": "Llegan a la costa.", "sesion-published": "on"})
        self.assertEqual(campaign.sessions.get().number, 1)
        summary = self.client.get(reverse("campaign_setup", args=[campaign.pk]) + "?paso=10").content.decode()
        self.assertIn("1 aventura(s), 1 misión(es)", summary)
        self.assertIn("El Archipiélago", summary)
        # The player sees the campaign, but not the assistant.
        self.client.force_login(self.lucia)
        self.assertEqual(self.client.get(reverse("home", args=[campaign.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse("campaign_setup", args=[campaign.pk])).status_code, 403)

    def test_an_empty_tab_saves_nothing_and_errors_keep_what_was_written(self):
        campaign = self.create()
        response = self.tab(campaign, 5)
        self.assertRedirects(response, reverse("campaign_setup", args=[campaign.pk]) + "?paso=6", fetch_redirect_response=False)
        self.assertFalse(Page.objects.filter(campaign=campaign).exists())
        # A faction without a name: the tab comes back with the text and the error.
        response = self.tab(campaign, 5, **{"paginas-0-body": "Sin nombre todavía."})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Sin nombre todavía.")
        self.assertFalse(Page.objects.filter(campaign=campaign).exists())

    def test_the_master_stays_and_nobody_is_master_and_player(self):
        campaign = self.create()
        response = self.tab(campaign, 1, masters=[self.carlos.pk])
        self.assertContains(response, "Tú tienes que seguir siendo máster")
        response = self.tab(campaign, 1, masters=[self.unai.pk], players=[self.unai.pk])
        self.assertContains(response, "no puede ser máster y jugador a la vez")
        self.assertTrue(campaign.is_master(self.unai))

    def test_other_campaigns_are_not_reachable(self):
        self.client.force_login(self.unai)
        other = Campaign.objects.exclude(masters=self.unai).exclude(players=self.unai).first()
        self.assertEqual(self.client.get(reverse("campaign_setup", args=[other.pk])).status_code, 404)


class RumourTests(DemoData):
    """«Rumores»: the master writes them in categories with a colour; players see the
    published ones, never their truth, nor who said them if that page is hidden."""

    def rumour(self, text):
        return Rumour.objects.get(campaign=self.corona, text__startswith=text)

    def test_a_compact_list_to_search_and_filter(self):
        import re
        page = self.player().get(self.url("rumours")).content.decode()
        self.assertIn('data-filtrar="#rumores"', page)
        self.assertNotIn("data-rumores-verdad", page)  # which ones to see by their truth: only the master
        self.assertFalse(re.search(r'data-verdad="[a-z]', page))  # nor the truth of each one
        self.client.force_login(self.carlos)
        page = self.client.get(self.url("rumours")).content.decode()
        self.assertIn("data-rumores-verdad", page)
        self.assertIn('data-verdad="medias"', page)
        self.assertIn('data-estado="oculto"', page)
        self.assertIn('id="rumores-grupo-oculto"', page)  # the master's blocks fold, remembered
        self.assertIn("data-rumores-pasos", page)  # ‹ › over the one open
        # Without JavaScript the search reloads with ?q=: by its words, without accents or capitals.
        page = self.client.get(self.url("rumours") + "?q=MORWEN").content.decode()
        self.assertIn("Lady Morwen paga", page)
        self.assertNotIn("otra mitad de la corona", page)

    def test_players_see_the_published_ones_without_their_truth(self):
        page = self.player().get(self.url("rumours")).content.decode()
        self.assertIn("Dicen que Lady Morwen paga en oro antiguo", page)
        self.assertNotIn("otra mitad de la corona", page)  # hidden
        self.assertNotIn("Verdad a medias", page)  # the truth is only for masters
        self.assertIn("Comunicado oficial", page)
        self.client.force_login(self.carlos)
        page = self.client.get(self.url("rumours")).content.decode()
        self.assertIn("otra mitad de la corona", page)
        self.assertIn("Verdad a medias", page)

    def test_the_category_filter(self):
        official = RumourCategory.objects.get(campaign=self.corona, name="Comunicado oficial")
        html = self.player().get(self.url("rumours") + f"?cat={official.pk}", **AJAX).json()["html"]
        self.assertIn("Puerto Gris por el Camino del Faro", html)
        self.assertNotIn("Lady Morwen paga", html)

    def test_who_said_it_is_not_linked_if_that_page_is_hidden(self):
        ithra = Page.objects.get(campaign=self.corona, title="Ithra")
        rumour = self.rumour("El santuario hundido")
        rumour.published = True
        rumour.save()
        page = self.player().get(self.url("rumours")).content.decode()
        self.assertIn("El santuario hundido guarda", page)
        self.assertNotIn(reverse("world_page", args=[self.corona.pk, ithra.slug]), page)

    def test_the_master_writes_publishes_and_deletes(self):
        rumour_category = RumourCategory.objects.get(campaign=self.corona, name="Noticia")
        self.client.force_login(self.carlos)
        self.client.post(self.url("rumours_new"), {"category": rumour_category.pk, "text": "El faro lleva tres noches apagado.",
                                                   "source": "Un pescador", "truth": "verdad"})
        rumour = self.rumour("El faro lleva")
        self.assertFalse(rumour.published)
        self.assertNotContains(self.player().get(self.url("rumours")), "El faro lleva")
        self.client.force_login(self.carlos)
        self.client.post(self.url("rumours_action", rumour.pk), {"accion": "publicar"}, **AJAX)
        self.assertContains(self.player().get(self.url("rumours")), "El faro lleva")
        self.client.force_login(self.carlos)
        self.client.post(self.url("rumours_action", rumour.pk), {"accion": "borrar"}, **AJAX)
        self.assertFalse(Rumour.objects.filter(pk=rumour.pk).exists())

    def test_only_masters_manage_rumours(self):
        rumour = self.rumour("Dicen que Lady Morwen")
        client = self.player()
        self.assertEqual(client.post(self.url("rumours_action", rumour.pk), {"accion": "borrar"}, **AJAX).status_code, 403)
        self.assertEqual(client.get(self.url("rumours_new")).status_code, 403)
        self.assertEqual(client.post(self.url("rumours_category"), {"accion": "crear", "nueva-name": "X", "nueva-color": "#000000"}).status_code, 403)

    def test_the_master_defines_the_categories(self):
        self.client.force_login(self.carlos)
        url = self.url("rumours_category")
        self.client.post(url, {"accion": "crear", "nueva-name": "Bando del rey", "nueva-color": "#B22222"}, **AJAX)
        royal = RumourCategory.objects.get(campaign=self.corona, name="Bando del rey")
        self.assertEqual(royal.color, "#B22222")
        response = self.client.post(url, {"accion": "crear", "nueva-name": "bando del rey", "nueva-color": "#000000"}, **AJAX)
        self.assertTrue(response.json()["error"])  # the same name
        self.client.post(url, {"accion": f"guardar:{royal.pk}", f"cat{royal.pk}-name": "Edicto real", f"cat{royal.pk}-color": "#DAA520"}, **AJAX)
        royal.refresh_from_db()
        self.assertEqual((royal.name, royal.color), ("Edicto real", "#DAA520"))
        legend = RumourCategory.objects.get(campaign=self.corona, name="Leyenda")
        self.client.post(url, {"accion": f"borrar:{legend.pk}"}, **AJAX)
        self.assertIsNone(self.rumour("En el Bosque de Ceniza").category)  # the rumour stays

    def test_a_new_campaign_gets_the_default_categories(self):
        campaign = Campaign.objects.create(name="Nueva", start_date=datetime.date(2026, 1, 1))
        self.assertEqual(list(campaign.rumour_categories.values_list("name", flat=True)),
                         ["Rumor", "Comunicado oficial", "Noticia", "Leyenda"])


def fake_open_meteo(day_and_night=True):
    """Stands in for Open-Meteo: one answer per place, day and night alternating."""
    calls = []

    def answer(url, params):
        calls.append(params)
        if "geocoding" in url:
            return {"results": [
                {"name": "Bilbao", "admin1": "País Vasco", "country": "España", "latitude": 43.26, "longitude": -2.93},
                {"name": "Bilbao", "admin1": "Madrid", "country": "España", "latitude": 40.43, "longitude": -3.70},
                {"name": "Bilbao", "admin1": "Tolima", "country": "Colombia", "latitude": 4.15, "longitude": -74.9},
            ]}
        count = len(params["latitude"].split(","))
        return [{"current": {"time": "2026-11-24T15:00", "temperature_2m": 14.6 + i, "is_day": (i + 1) % 2 if day_and_night else 1,
                             "weather_code": 61, "wind_speed_10m": 31.0, "precipitation": 1.2}} for i in range(count)]
    return answer, calls


@override_settings(CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}})
class WeatherTests(DemoData):
    """The map's weather layer: live weather of real places (weather.py, mocked here)."""

    def setUp(self):
        cache.clear()
        self.valcendra = self.corona.maps.get(name="Valcendra")

    def layer(self, user):
        self.client.force_login(user)
        return self.client.get(self.url("map_weather", self.valcendra.pk), **AJAX).json()

    def test_one_request_for_the_map_then_the_cache(self):
        answer, calls = fake_open_meteo()
        with mock.patch("CampaignManager.weather._get_json", side_effect=answer):
            data = self.layer(self.carlos)
            self.layer(self.carlos)
        self.assertEqual(len(calls), 1)  # four regions, one request; the second page uses the stored values
        self.assertEqual(len(calls[0]["latitude"].split(",")), 4)
        self.assertIn("tiempo-insignia", data["layer"])
        self.assertIn("15°", data["layer"])
        self.assertIn("💨31", data["layer"])  # windy: shown
        self.assertIn("💧1.2", data["layer"])  # raining: shown

    def test_day_and_night_follow_each_real_place(self):
        answer, _ = fake_open_meteo()
        with mock.patch("CampaignManager.weather._get_json", side_effect=answer):
            data = self.layer(self.carlos)
        self.assertIn('class="region-tiempo noche"', data["layer"])
        self.assertIn('class="region-tiempo"', data["layer"])
        self.assertIn("🌙", data["layer"])
        self.assertIn("☀️", data["layer"])
        self.assertIn("de noche", data["caption"])
        self.assertIn("de día", data["caption"])

    def test_one_clock_the_campaigns(self):
        self.corona.time_zone = "Asia/Tokyo"
        self.corona.save()
        answer, _ = fake_open_meteo()
        with mock.patch("CampaignManager.weather._get_json", side_effect=answer):
            caption = self.layer(self.lucia)["caption"]
        tokyo = timezone.localtime(timezone.now(), timezone.get_fixed_timezone(9 * 60)).strftime("%H:%M")
        self.assertIn("Asia/Tokyo", caption)
        self.assertIn(tokyo, caption)

    def test_api_down_shows_the_last_values_or_nothing(self):
        broken = mock.patch("CampaignManager.weather._get_json", side_effect=weather.WeatherUnavailable("down"))
        with broken:
            data = self.layer(self.carlos)  # never fetched: nothing to show, but the page works
        self.assertNotIn("tiempo-insignia", data["layer"])
        self.assertIn("no responde", data["caption"])
        cache.clear()
        answer, _ = fake_open_meteo()
        with mock.patch("CampaignManager.weather._get_json", side_effect=answer):
            self.layer(self.carlos)
        WeatherRegion.objects.update(weather_at=timezone.now() - datetime.timedelta(hours=2))
        with broken as down:
            data = self.layer(self.carlos)
            self.layer(self.carlos)
        self.assertEqual(down.call_count, 1)  # after failing, it waits before calling again
        self.assertIn("tiempo-insignia", data["layer"])  # the last values
        self.assertIn("datos de hace 120 min", data["caption"])

    def test_players_see_the_layer_but_not_hidden_regions_nor_real_places(self):
        answer, _ = fake_open_meteo()
        with mock.patch("CampaignManager.weather._get_json", side_effect=answer):
            data = self.layer(self.lucia)
        self.assertIn("Costa de Puerto Gris", data["caption"])
        self.assertNotIn("Santuario hundido", data["caption"] + data["layer"])  # its location is hidden
        self.assertNotIn("Bilbao", data["caption"])  # the real place is the master's business
        self.assertEqual(data["layer"].count("<ellipse") + data["layer"].count("<polygon"), 3)

    def test_only_the_master_links_and_unlinks(self):
        add, region = self.url("map_weather_add", self.valcendra.pk), WeatherRegion.objects.first()
        client = self.player()
        self.assertEqual(client.post(add, {"name": "X", "place": "43, -2", "location": ""}).status_code, 403)
        self.assertEqual(client.post(self.url("map_weather_delete", region.pk)).status_code, 403)
        self.assertEqual(client.get(self.url("map_weather_search") + "?q=Bilbao").status_code, 403)
        self.assertEqual(WeatherRegion.objects.count(), 4)

    def test_the_master_links_a_location_or_a_drawn_region(self):
        add = self.url("map_weather_add", self.valcendra.pk)
        robleda = self.valcendra.locations.get(name="Robleda")
        answer, _ = fake_open_meteo()
        self.client.force_login(self.carlos)
        with mock.patch("CampaignManager.weather._get_json", side_effect=answer):
            # A location, with the place written as «City, Country»: the country narrows the search.
            self.client.post(add, {"name": "Robleda", "location": robleda.pk, "place": "Bilbao, Colombia"}, **AJAX)
            # A drawn region, with coordinates.
            self.client.post(add, {"name": "Las Marismas", "location": "", "points": "10,80 30,80 20,95", "place": "52.37, 4.89"}, **AJAX)
            # Neither a location nor 3 points.
            response = self.client.post(add, {"name": "Nada", "location": "", "points": "10,10 20,20", "place": "1, 1"}, **AJAX)
            found = self.client.get(self.url("map_weather_search") + "?q=Bilbao, Madrid").json()["results"]
        self.assertTrue(response.json()["error"])
        linked = WeatherRegion.objects.get(name="Robleda")
        self.assertEqual((linked.location, linked.place_name, linked.latitude), (robleda, "Bilbao, Tolima, Colombia", 4.15))
        drawn = WeatherRegion.objects.get(name="Las Marismas")
        self.assertEqual((drawn.points, drawn.latitude, drawn.longitude), ([[10, 80], [30, 80], [20, 95]], 52.37, 4.89))
        self.assertEqual([p["name"] for p in found], ["Bilbao, Madrid, España"])
        self.client.post(self.url("map_weather_delete", drawn.pk), **AJAX)
        self.assertFalse(WeatherRegion.objects.filter(pk=drawn.pk).exists())



class MapNamesTests(DemoData):
    """The map can hide the places' names (to see the weather zones): a «Nombres» switch, and
    each pin keeps its name on hover."""

    def test_the_switch_and_the_names_on_hover(self):
        the_map = Map.objects.filter(campaign=self.corona).exclude(image="").first()
        page = self.player().get(self.url("map") + f"?mapa={the_map.pk}").content.decode()
        self.assertIn("data-nombres", page)
        location = the_map.locations.exclude(status="oculto").first()
        self.assertIn(f'title="{location.name}"', page)


class MapImportanceTests(DemoData):
    """Places are main (capitals, key places) or secondary. The map can hide the secondary ones,
    or all (mesa.js, «Lugares»); with the weather layer on, it does not draw the party's route."""

    def setUp(self):
        self.valcendra = Map.objects.get(campaign=self.corona, name="Valcendra")
        self.minor = self.valcendra.locations.get(name="Paso del Cuervo")
        self.main = self.valcendra.locations.get(name="Puerto Gris")

    def map_page(self, client, query=""):
        return client.get(self.url("map") + f"?mapa={self.valcendra.pk}{query}").content.decode()

    def test_pins_carry_their_importance_and_the_main_ones_are_drawn_on_top(self):
        self.assertEqual(self.minor.importance, MapLocation.Importance.SECUNDARIO)
        self.assertEqual(self.main.importance, MapLocation.Importance.PRINCIPAL)
        page = self.map_page(self.player())
        self.assertIn('class="pin conocido lugar-secundario"', page)
        self.assertIn('class="pin visitado lugar-principal"', page)
        self.assertIn("data-lugares", page)  # the «Lugares» switch
        # Secondary pins come first in the page, so the main ones overlap them.
        self.assertLess(page.index('pin conocido lugar-secundario'), page.index('pin visitado lugar-principal'))
        # The list beside the map: the secondary places, in a part that folds.
        folded = page[page.index("data-secundarios"):]
        self.assertIn(self.minor.name, folded)
        self.assertNotIn(f">{self.main.name}<", folded)

    def test_the_home_page_map_has_the_switch_too(self):
        page = self.player().get(self.url("home")).content.decode()
        self.assertIn("data-lugares", page)
        self.assertIn("lugar-secundario", page)

    def test_the_master_changes_a_places_importance(self):
        self.client.force_login(self.carlos)
        page = self.map_page(self.client, f"&lugar={self.minor.pk}")
        self.assertIn('name="valor" value="principal"', page)
        response = self.client.post(self.url("map_location_action", self.minor.pk),
                                    {"accion": "importancia", "valor": "principal"}, **AJAX)
        self.assertIn("principal", response.json()["msg"])
        self.minor.refresh_from_db()
        self.assertEqual(self.minor.importance, MapLocation.Importance.PRINCIPAL)
        bad = self.client.post(self.url("map_location_action", self.minor.pk), {"accion": "importancia", "valor": "capital"}, **AJAX)
        self.assertEqual(bad.status_code, 404)

    def test_players_cannot_change_it(self):
        response = self.player().post(self.url("map_location_action", self.main.pk),
                                      {"accion": "importancia", "valor": "secundario"}, **AJAX)
        self.assertEqual(response.status_code, 403)
        self.main.refresh_from_db()
        self.assertEqual(self.main.importance, MapLocation.Importance.PRINCIPAL)

    def test_a_new_place_can_be_secondary(self):
        self.client.force_login(self.carlos)
        self.client.post(self.url("map_location_add", self.valcendra.pk),
                         {"name": "Molino viejo", "x": "40", "y": "40", "status": "conocido", "importance": "secundario"}, **AJAX)
        self.assertEqual(self.valcendra.locations.get(name="Molino viejo").importance, MapLocation.Importance.SECUNDARIO)

    def test_the_weather_view_hides_the_route(self):
        self.client.force_login(self.carlos)
        plain = self.map_page(self.client)
        self.assertNotIn("con-tiempo", plain)
        self.assertIn("<polyline", plain)
        with mock.patch("CampaignManager.weather.refresh", return_value=True):
            page = self.map_page(self.client, "&tiempo=1")
        self.assertIn('id="mapa-seccion" class="fila con-tiempo"', page)
        # The slider and «Editar el camino» are marked to hide with it (mesa.css)...
        self.assertEqual(page.count("ruta-controles"), 2)
        # ...but not while the master is shaping the route.
        with mock.patch("CampaignManager.weather.refresh", return_value=True):
            editing = self.map_page(self.client, "&tiempo=1&recorrido=1")
        self.assertNotIn("ruta-controles", editing)


class ArcaneWarriorTests(DemoData):
    """Aegis: the Arcane Warrior is the Explorador with combat magic instead of spells: magic
    points («a») 10 + 2 per level, spent on the add-ons of its class (Leah's sheet)."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.warrior = CharacterClass.objects.get(name="Arcane Warrior")
        cls.explorer = CharacterClass.objects.get(name="Explorador")
        # Leah at level 9: Dexterity 17 (+3), so 28 «a» and «salvación a superar» 15.
        cls.leah = Character.objects.create(
            name="Leah", race=Race.objects.get(name="Humano"), char_class=cls.warrior, player=cls.lucia, level=9, xp=48000,
            hp=63, temp_hp=63, ac=15, strength=12, dexterity=17, constitution=18, intelligence=10, wisdom=10, charisma=14,
            magic_points=28)
        cls.leah.campaigns.add(cls.corona)

    def addon(self, name):
        return ClassAddon.objects.get(char_class=self.warrior, name=name)

    def use(self, addon, client=None, **data):
        client = client or self.player()
        return client.post(self.url("sheet_action", self.leah.pk), {"accion": "anadido", "anadido": addon.pk, **data}, **AJAX)

    def test_it_is_the_explorador_without_spellcasting(self):
        def links(char_class):
            return {(row.ability.name, row.level_required) for row in char_class.classability_set.select_related("ability")}
        self.assertEqual(links(self.warrior), links(self.explorer) - {("Lanzamiento de conjuros", 1)} | {("Magia de combate", 1)})
        self.assertEqual([s.name for s in self.warrior.subclasses.all()], [s.name for s in self.explorer.subclasses.all()])
        self.assertEqual(
            {(r.ability_id, r.level_required) for r in self.warrior.subclasses.get().subclassability_set.all()},
            {(r.ability_id, r.level_required) for r in self.explorer.subclasses.get().subclassability_set.all()})
        self.assertEqual((hit_die(self.warrior), self.warrior.primary_ability), (10, self.explorer.primary_ability))
        self.assertEqual((self.warrior.magic, self.warrior.aegis_only, self.warrior.spells.count()), ("combate", True, 0))
        self.assertEqual([g["kind"] for g in self.warrior.addon_groups()], ["espada", "arco", "buff", "defensa"])
        self.assertEqual(self.warrior.addons.count(), 20)

    def test_magic_points_and_saving_throw_as_on_leahs_sheet(self):
        self.assertEqual([rules.class_magic_points("combate", level) for level in (1, 9, 20)], [12, 28, 50])
        self.assertEqual((self.leah.magic_points_max, self.leah.addon_save_dc, self.leah.has_magic), (28, 15, True))
        self.assertEqual(level_up_plan(self.leah, self.corona)["magic_after"], 30)

    def test_the_sheet_shows_the_addons_and_using_one_spends_its_cost(self):
        page = self.player().get(self.url("sheet", self.leah.pk) + "?tab=spells").content.decode()
        for text in ("Añadidos de la clase", "Flecha Trueno", "1a-5a", "Salvación a superar 15", "Puntos de magia («a»)"):
            self.assertIn(text, page)
        self.assertIn(">Añadidos</a>", page)  # the tab, instead of «Conjuros»
        self.assertNotIn("No conoce conjuros", page)
        response = self.use(self.addon("Flecha Trueno"))
        self.assertEqual(response.json()["msg"], "Leah usa Flecha Trueno (5a): le quedan 23 de 28 puntos de magia.")
        self.use(self.addon("Escudo"), coste="3")  # the player chooses how many: 4 × 3 temporary hit points
        self.leah.refresh_from_db()
        self.assertEqual(self.leah.magic_points, 20)

    def test_an_addon_cannot_cost_more_than_its_range_nor_more_than_what_is_left(self):
        self.assertTrue(self.use(self.addon("Escudo"), coste="6").json()["error"])
        Character.objects.filter(pk=self.leah.pk).update(magic_points=4)
        response = self.use(self.addon("Parálisis"))
        self.assertTrue(response.json()["error"])
        self.assertIn("cuesta 5a y le quedan 4", response.json()["msg"])
        self.leah.refresh_from_db()
        self.assertEqual(self.leah.magic_points, 4)

    def test_only_the_addons_of_its_own_class(self):
        aria = Character.objects.get(name="Aria")
        response = self.player().post(self.url("sheet_action", aria.pk), {"accion": "anadido", "anadido": self.addon("Flecha").pk}, **AJAX)
        self.assertEqual(response.status_code, 404)
        brom = Character.objects.get(name="Brom")  # another player's character
        response = self.player().post(self.url("sheet_action", brom.pk), {"accion": "anadido", "anadido": self.addon("Flecha").pk}, **AJAX)
        self.assertEqual(response.status_code, 403)

    def test_the_paper_sheet_has_the_addons_table(self):
        self.lucia.sheet_view = User.SheetView.FICHA
        self.lucia.save(update_fields=["sheet_view"])
        page = self.player().get(self.url("sheet", self.leah.pk)).content.decode()
        for text in ("hoja-anadidos", "Bombardeo Perfecto", "¿Efectos Secundarios?", "Buffs", '<b class="hoja-num">15</b>'):
            self.assertIn(text, page)
        self.assertNotIn("hoja-magia", page)  # no spells table: it knows none

    def test_only_aegis_campaigns_offer_it(self):
        url = self.url("creator") + "?paso=1"
        self.client.force_login(User.objects.get(username="unai"))
        self.assertIn("Arcane Warrior", self.client.get(url).content.decode())
        self.corona.ruleset = Campaign.Ruleset.SRD
        self.corona.save(update_fields=["ruleset"])
        self.assertNotIn("Arcane Warrior", self.client.get(url).content.decode())
        response = self.client.post(url, {"paso": "1", "ir": "siguiente", "char_class": self.warrior.pk})
        self.assertEqual(response.status_code, 200)  # not a valid choice: the step shows the error
        self.assertIn("char_class", response.context["form"].errors)

    def test_the_catalog_shows_its_addons(self):
        page = self.player().get(reverse("character_class_detail", args=[self.warrior.pk])).content.decode()
        for text in ("Aegis", "Añadidos de la clase", "Empuje y Derribo", "1a-5a", "Magia de combate"):
            self.assertIn(text, page)


class ArcaneWarriorMigrationTests(TestCase):
    """A database that already had the SRD catalog gets the Arcane Warrior from migration 0032;
    an empty one, from fixtures/clases_aegis.json. Both must make the same class."""
    fixtures = ["datos_iniciales_srd"]

    def test_the_migration_makes_the_class_of_the_fixture(self):
        migration = importlib.import_module("CampaignManager.migrations.0032_arcane_warrior")
        migration.add_arcane_warrior(django_apps)
        migration.add_arcane_warrior(django_apps)  # a second time changes nothing
        warrior = CharacterClass.objects.get(name="Arcane Warrior")
        rows = json.loads((Path(__file__).parent / "fixtures" / "clases_aegis.json").read_text(encoding="utf-8"))
        by_model = {}
        for row in rows:
            by_model.setdefault(row["model"].split(".")[1], []).append(row)
        fixture_class = by_model["characterclass"][0]["fields"]
        for field in ("name", "primary_ability", "description", "magic", "aegis_only"):
            self.assertEqual(getattr(warrior, field), fixture_class[field], field)
        names = dict(Ability.objects.values_list("pk", "name"))
        names.update({row["pk"]: row["fields"]["name"] for row in by_model["ability"]})
        self.assertEqual(
            sorted((names[r["fields"]["ability"]], r["fields"]["level_required"]) for r in by_model["classability"]),
            sorted((r.ability.name, r.level_required) for r in warrior.classability_set.select_related("ability")))
        self.assertEqual(Ability.objects.get(name="Magia de combate").description, by_model["ability"][0]["fields"]["description"])
        self.assertEqual(
            sorted((names[r["fields"]["ability"]], r["fields"]["level_required"]) for r in by_model["subclassability"]),
            sorted((r.ability.name, r.level_required) for r in SubclassAbility.objects.filter(subclass__char_class=warrior)))
        self.assertEqual(
            [tuple(r["fields"][k] for k in ("kind", "order", "name", "cost", "max_cost", "effect")) for r in by_model["classaddon"]],
            [(a.kind, a.order, a.name, a.cost, a.max_cost, a.effect) for a in warrior.addons.all()])


class PortraitCardTests(DemoData):
    """«Personajes»: each party member's card opens with its portrait (or its initial) and its name."""

    def test_portraits_and_names_on_the_cards(self):
        aria = Character.objects.get(name="Aria")
        aria.portrait = "https://ejemplo.org/aria.png"
        aria.save(update_fields=["portrait"])
        page = self.player().get(self.url("characters")).content.decode()
        self.assertIn(f'<img src="{aria.portrait}" referrerpolicy="no-referrer"', page)
        self.assertIn('<h3 class="retrato-nombre">Aria</h3>', page)
        self.assertIn('<h3 class="retrato-nombre">Brom</h3>', page)  # without a portrait: its initial
        self.assertIn('class="retrato-inicial" aria-hidden="true">B<', page)
        # «Añadir retrato» only on the cards one can edit that have no portrait yet.
        self.assertNotIn("Añadir retrato", page)
        Character.objects.filter(pk=aria.pk).update(portrait="")
        self.assertIn("Añadir retrato", self.player().get(self.url("characters")).content.decode())

    def test_the_dead_leave_the_party_for_the_fallen(self):
        page = self.player().get(self.url("characters"))
        self.assertNotContains(page, 'id="fallecidos"')  # nobody dead: no button, no list
        self.assertNotContains(page, "data-alternar")
        brom = Character.objects.get(name="Brom")
        Character.objects.filter(pk=brom.pk).update(dead=True)
        response = self.player().get(self.url("characters"))
        self.assertNotIn(brom, response.context["party"])
        self.assertEqual(response.context["fallen"], [brom])
        page = response.content.decode()
        self.assertIn('data-alternar="fallecidos"', page)  # the button beside «El grupo»
        self.assertIn('<section id="fallecidos"', page)
        fallen = page[page.index('<section id="fallecidos"'):page.index("</section>", page.index('<section id="fallecidos"'))]
        self.assertIn(" hidden>", fallen[:fallen.index("\n")])  # closed until the button opens it
        self.assertIn(">Brom</h3>", fallen)
        self.assertIn("Fallecido", fallen)
        # Without JavaScript, the button reloads the page with the list open.
        page = self.player().get(self.url("characters") + "?fallecidos=1").content.decode()
        self.assertNotIn(" hidden>", page[page.index('<section id="fallecidos"'):].split("\n")[0])
        # The master gives no XP to the dead.
        self.client.force_login(self.carlos)
        self.assertNotIn(brom, self.client.get(self.url("characters")).context.get("xp_party") or [])


class RouteColourTests(DemoData):
    """Each stretch of the party's route has its own colour, chosen by the master (mesa.js draws it as small arrows)."""

    def setUp(self):
        self.moves = list(PartyMove.objects.filter(map__campaign=self.corona).select_related("location", "map"))
        self.move = self.moves[1]

    def paint(self, user, color):
        self.client.force_login(user)
        return self.client.post(self.url("map_move_color", self.move.pk), {"color": color}, **AJAX)

    def test_the_master_gives_a_stretch_its_colour(self):
        response = self.paint(self.carlos, "#2b6cb0")
        self.assertFalse(response.json()["error"])
        self.move.refresh_from_db()
        self.assertEqual(self.move.color, "#2B6CB0")
        page = self.player().get(self.url("map") + f"?mapa={self.move.map_id}").content.decode()
        self.assertIn(f'data-tramo="{self.move.pk}" fill="none" stroke="#2B6CB0"', page)
        self.assertIn("--color:#2B6CB0", page)  # its arrow head too
        # The others keep the copper of before.
        self.assertIn(f'data-tramo="{self.moves[2].pk}" fill="none" stroke="#BC6C25"', page)

    def test_only_a_colour_and_only_the_master(self):
        self.assertTrue(self.paint(self.carlos, "azul").json()["error"])
        self.assertEqual(self.paint(self.lucia, "#000000").status_code, 403)
        self.move.refresh_from_db()
        self.assertEqual(self.move.color, "#BC6C25")

    def test_the_route_editor_offers_a_colour_for_each_stretch(self):
        self.client.force_login(self.carlos)
        page = self.client.get(self.url("map") + f"?mapa={self.move.map_id}&recorrido=1").content.decode()
        self.assertIn(self.url("map_move_color", self.move.pk), page)
        self.assertIn('type="color" name="color" value="#bc6c25" list="colores-ruta"', page)

    def test_a_new_stretch_keeps_the_colour_of_the_one_before(self):
        last = self.moves[-1]
        PartyMove.objects.filter(pk=last.pk).update(color="#6B46C1")
        place = MapLocation.objects.filter(map=last.map).exclude(pk=last.location_id).first()
        self.client.force_login(self.carlos)
        self.client.post(self.url("map_location_action", place.pk), {"accion": "grupo"}, **AJAX)
        self.assertEqual(PartyMove.objects.filter(map=last.map).last().color, "#6B46C1")


class AdventureLookTests(DemoData):
    """Adventures and missions can have a colour and a small header image; a mission without
    a colour takes its adventure's."""

    def setUp(self):
        self.adventure = Quest.objects.filter(campaign=self.corona, parent__isnull=True, status="activa").first()

    def save(self, quest, **fields):
        data = {"title": quest.title, "description": quest.description, "status": quest.status,
                "start_session": quest.start_session_id or "", "end_session": quest.end_session_id or "", "giver": quest.giver_id or "",
                "parent": quest.parent_id or "", "objectives-TOTAL_FORMS": "0", "objectives-INITIAL_FORMS": "0", **fields}
        self.client.force_login(self.carlos)
        return self.client.post(self.url("diary_quest_edit", quest.pk), data)

    def test_a_colour_from_the_palette_another_or_none(self):
        self.save(self.adventure, color="#2B6CB0")
        self.adventure.refresh_from_db()
        self.assertEqual(self.adventure.color, "#2B6CB0")
        self.save(self.adventure, color="otro", color_otro="#12ab9f")  # «Otro»: the browser's colour picker
        self.adventure.refresh_from_db()
        self.assertEqual(self.adventure.color, "#12AB9F")
        response = self.save(self.adventure, color="otro", color_otro="verde")
        self.assertEqual(response.status_code, 200)  # the form again, with the error
        self.save(self.adventure, color="")
        self.adventure.refresh_from_db()
        self.assertEqual(self.adventure.color, "")

    def test_a_mission_takes_its_adventures_colour(self):
        Quest.objects.filter(pk=self.adventure.pk).update(color="#9E2A2B")
        mission = Quest.objects.create(campaign=self.corona, title="Buscar al traductor", parent=self.adventure)
        own = Quest.objects.create(campaign=self.corona, title="Pagar la deuda", parent=self.adventure, color="#2F855A")
        self.assertEqual(Quest.objects.get(pk=mission.pk).shown_color, "#9E2A2B")
        page = self.player().get(self.url("diary")).content.decode()
        self.assertIn(f'id="aventura-{mission.pk}" class="mision con-color" style="--aventura:#9E2A2B"', page)
        self.assertIn(f'id="aventura-{own.pk}" class="mision con-color" style="--aventura:#2F855A"', page)
        self.assertIn('class="punto-color" style="background:#9E2A2B"', self.player().get(self.url("home")).content.decode())

    def test_a_cover_shows_as_a_header_and_can_be_removed(self):
        cover = "https://ejemplo.org/portada.png"
        self.save(self.adventure, cover=cover)
        self.adventure.refresh_from_db()
        self.assertEqual(self.adventure.cover, cover)
        page = self.player().get(self.url("diary")).content.decode()
        self.assertIn(f'<img class="aventura-portada" src="{cover}"', page)
        self.client.force_login(self.carlos)
        form = self.client.get(self.url("diary_quest_edit", self.adventure.pk)).content.decode()
        self.assertIn("data-selector-imagen", form)  # the picker: upload a file or paste a link
        self.assertIn(f'name="cover" value="{cover}"', form)
        self.assertNotIn('enctype="multipart/form-data"', form)  # no file goes with the form, only the URL
        response = self.save(self.adventure, cover="blob:http://127.0.0.1:8000/1234")
        self.assertEqual(response.status_code, 200)  # the form again, with the error
        self.save(self.adventure, cover="")
        self.adventure.refresh_from_db()
        self.assertEqual(self.adventure.cover, "")


class BattleTableTests(DemoData):
    """«Turnos» as a table of cards: the party on one side, those who fight it on the other,
    with whose turn it is and who comes next; the master can move a card to the other side.
    The turns here go one by one (SRD); by sides (Aegis), see SideTurnsTests."""

    def setUp(self):
        Encounter.objects.filter(campaign=self.corona, active=True).update(by_sides=False)
        self.encounter = Encounter.objects.get(campaign=self.corona, active=True)
        self.orc = Combatant.objects.filter(encounter=self.encounter, character__is_npc=True).first()

    def test_two_sides_of_cards(self):
        self.client.force_login(self.carlos)
        response = self.client.get(self.url("turns"))
        party = {r["c"].pk for r in response.context["party_rows"]}
        enemies = {r["c"].pk for r in response.context["enemy_rows"]}
        combatants = list(self.encounter.combatants.select_related("character"))
        self.assertEqual(party, {c.pk for c in combatants if c.character and not c.character.is_npc})
        self.assertEqual(enemies, {c.pk for c in combatants} - party)
        page = response.content.decode()
        actor = combatants[self.encounter.turn_index]
        after = combatants[(self.encounter.turn_index + 1) % len(combatants)]
        self.assertIn(f'id="combatiente-{actor.pk}" class="carta actual lado-', page)
        self.assertIn(f'id="combatiente-{after.pk}" class="carta siguiente', page)
        self.assertIn('class="campo-batalla"', page)
        # Writing a number and pressing Enter deals damage: its box has a form of its own, whose first button is «Daño»
        # (the − and + of the dials, in another form, never answer the Enter).
        card = page[page.index(f'id="combatiente-{actor.pk}"'):]
        damage = card[card.index('class="carta-dano"'):]
        damage = damage[:damage.index("</form>")]
        self.assertLess(damage.index('name="cantidad"'), damage.index('value="dano"'))
        self.assertNotIn('value="vida_menos"', damage)
        self.assertIn('value="vida_menos"', card[:card.index("</article>")])

    def test_the_cards_are_a_grid_of_tiles_that_unfold(self):
        """Each fighter is a tile (its picture and name) that unfolds into its card; how many tiles a row
        each side shows is chosen on the page, and the list carries the versions of our CSS and JS."""
        self.client.force_login(self.carlos)
        page = self.client.get(self.url("turns")).content.decode()
        card = page[page.index(f'<details id="combatiente-{self.orc.pk}" class="carta'):]
        card = card[:card.index("</details>\n")]
        self.assertIn('<summary class="carta-retrato', card)
        self.assertIn(f'<span class="carta-ficha-nombre">{self.orc.display_name}</span>', card)
        self.assertLess(card.index("</summary>"), card.index('value="dano"'))  # the actions, inside the card
        self.assertIn('data-tamano-cartas>', page)  # hidden without JS by the CSS, not by `hidden`: a refresh must not move the page
        for n in ("auto", "2", "3", "4", "5", "6"):
            self.assertIn(f'data-columnas="{n}"', page)
        self.assertRegex(page, r'data-recursos="/static/css/mesa\.css\?v=\d+ /static/js/mesa\.js\?v=\d+ '
                               r'/static/css/editores\.css\?v=\d+ /static/js/editores\.js\?v=\d+ '
                               r'/static/css/cartas\.css\?v=\d+ /static/js/cartas\.js\?v=\d+"')
        # The cards' own style and behaviour, only on this page.
        self.assertRegex(page, r'<link rel="stylesheet" href="/static/css/cartas\.css\?v=\d+">')
        self.assertRegex(page, r'<script src="/static/js/cartas\.js\?v=\d+"></script>')
        # Players see the tiles of the enemies without their hit point bar.
        html = self.player().get(self.url("turns"), **AJAX).json()["html"]
        tile = html[html.index(f'<details id="combatiente-{self.orc.pk}"'):]
        tile = tile[:tile.index("</summary>")]
        self.assertNotIn('class="barra vida"', tile)

    def test_the_master_moves_a_card_to_the_other_side(self):
        self.client.force_login(self.carlos)
        response = self.client.post(self.url("turns_action"), {"accion": "lado", "combatiente": self.orc.pk}, **AJAX)
        self.assertIn("lucha ahora con el grupo", response.json()["msg"])
        self.orc.refresh_from_db()
        self.assertEqual(self.orc.side, Combatant.Side.GRUPO)
        self.assertIn(self.orc.pk, {r["c"].pk for r in self.client.get(self.url("turns")).context["party_rows"]})
        self.assertEqual(self.player().post(self.url("turns_action"), {"accion": "lado", "combatiente": self.orc.pk}, **AJAX).status_code, 403)

    def test_players_see_the_enemy_cards_without_their_numbers(self):
        html = self.player().get(self.url("turns"), **AJAX).json()["html"]
        self.assertIn(f'id="combatiente-{self.orc.pk}"', html)
        self.assertNotIn(f'data-valor="vida-{self.orc.pk}"', html)
        card = html[html.index(f'id="combatiente-{self.orc.pk}"'):html.index("</article>", html.index(f'id="combatiente-{self.orc.pk}"'))]
        self.assertNotIn('value="dano"', card)

    def test_the_master_decides_who_acts(self):
        self.client.force_login(self.carlos)
        combatants = list(self.encounter.combatants.all())
        actor = combatants[self.encounter.turn_index]
        chosen = next(c for c in combatants if c != actor)
        response = self.client.post(self.url("turns_action"), {"accion": "turno", "combatiente": chosen.pk}, **AJAX)
        self.assertEqual(response.json()["msg"], f"Turno de {chosen.display_name}.")
        self.encounter.refresh_from_db()
        self.assertEqual(list(self.encounter.combatants.all())[self.encounter.turn_index], chosen)
        # Moving a card in the order keeps the turn with whoever has it.
        first = combatants[0]
        self.client.post(self.url("turns_action"), {"accion": "despues", "combatiente": first.pk}, **AJAX)
        order = list(self.encounter.combatants.all())
        self.assertEqual(order[1], first)
        self.encounter.refresh_from_db()
        self.assertEqual(order[self.encounter.turn_index], chosen)
        # A new round when the master says so: the first of the order acts.
        round_before = self.encounter.round
        self.client.post(self.url("turns_action"), {"accion": "ronda"}, **AJAX)
        self.encounter.refresh_from_db()
        self.assertEqual((self.encounter.round, self.encounter.turn_index), (round_before + 1, 0))
        for action in ("turno", "antes", "ronda"):
            self.assertEqual(self.player().post(self.url("turns_action"), {"accion": action, "combatiente": first.pk},
                                                **AJAX).status_code, 403)

    def test_a_red_veil_tells_how_wounded_a_fighter_looks(self):
        from .views_turns import wound_label, wound_level
        # A step per tenth lost, rounded up: the first point lost is step 1 (barely a tint), not a quarter's red.
        self.assertEqual([wound_level(hp, 100) for hp in (100, 99, 90, 89, 75, 60, 30, 10, 1, 0, -5)],
                         [0, 1, 1, 2, 3, 4, 7, 9, 10, 10, 10])
        self.assertEqual([wound_level(hp, 56) for hp in (56, 55, 50, 28)], [0, 1, 2, 5])
        self.assertEqual(wound_level(None, None), 0)
        self.assertEqual([wound_label(n) for n in (0, 1, 2, 3, 5, 6, 7, 8, 10)],
                         ["", "Rasguños", "Rasguños", "Herido", "Herido", "Malherido", "Malherido", "Al límite", "Al límite"])
        character = self.orc.character
        hp = max(1, character.hp // 3)
        Character.objects.filter(pk=character.pk).update(temp_hp=hp)
        html = self.player().get(self.url("turns"), **AJAX).json()["html"]
        card = html[html.index(f'id="combatiente-{self.orc.pk}"'):]
        self.assertIn(f'class="carta-retrato herida-{wound_level(hp, character.hp)}"', card)  # the player sees how it looks...
        self.assertNotIn(f'data-valor="vida-{self.orc.pk}"', html)  # ...not its hit points

    def template(self, name):
        """An NPC template of the campaign, made from the orc's sheet."""
        sheet = Character.objects.get(pk=self.orc.character_id)
        sheet.pk, sheet.template, sheet.name = None, None, name
        sheet._state.adding = True
        sheet.save()
        sheet.campaigns.set([self.corona])
        return sheet

    def test_a_pair_takes_one_turn(self):
        shayne, aurox = self.template("Shayne"), self.template("Aurox")
        shayne.acts_with = aurox
        shayne.save()
        aurox.acts_with = shayne
        aurox.save()
        self.client.force_login(self.carlos)
        act = self.url("turns_action")
        response = self.client.post(act, {"accion": "anadir", "plantilla": shayne.pk}, **AJAX)
        self.assertEqual(response.json()["msg"], "Shayne 1 y Aurox 1 entran en el combate: actúan a la vez.")
        order = list(self.encounter.combatants.select_related("character"))
        self.assertEqual([c.display_name for c in order[-2:]], ["Shayne 1", "Aurox 1"])
        pair = order[-2:]
        # The turn to one of them is the turn to both.
        response = self.client.post(act, {"accion": "turno", "combatiente": pair[1].pk}, **AJAX)
        self.assertEqual(response.json()["msg"], "Turno de Shayne 1 y Aurox 1.")
        context = self.client.get(self.url("turns")).context
        self.assertEqual([r["c"] for r in context["actor_rows"]], pair)
        self.assertEqual(context["actor_names"], "Shayne 1 y Aurox 1")
        self.assertContains(self.client.get(self.url("turns")), "A la vez con Aurox 1")
        # «Siguiente» passes both: a new round, since they were last.
        round_before = Encounter.objects.get(pk=self.encounter.pk).round
        self.client.post(act, {"accion": "siguiente"}, **AJAX)
        self.encounter.refresh_from_db()
        self.assertEqual((self.encounter.round, self.encounter.turn_index), (round_before + 1, 0))
        # ‹ moves the pair as one; by initiative, the partner goes right behind the first of the two.
        self.client.post(act, {"accion": "antes", "combatiente": pair[0].pk}, **AJAX)
        names = [c.display_name for c in self.encounter.combatants.all()]
        self.assertEqual(names[-3:][:2], ["Shayne 1", "Aurox 1"])
        Combatant.objects.filter(pk=pair[0].pk).update(initiative=30)
        Combatant.objects.filter(pk=pair[1].pk).update(initiative=-5)
        self.client.post(act, {"accion": "ordenar"}, **AJAX)
        names = [c.display_name for c in self.encounter.combatants.all()]
        self.assertEqual(names[:2], ["Shayne 1", "Aurox 1"])

    def test_states_go_on_the_cards(self):
        from .views_turns import effect_kind
        self.assertEqual([effect_kind(n) for n in ("Quemado", "Sangrando", "Congelado", "Envenenado", "Ensordecido")],
                         ["quemado", "sangrado", "helado", "envenenado", ""])
        burning = Effect.objects.get(name="Quemado")
        act = self.url("turns_action")
        self.client.force_login(self.carlos)
        response = self.client.post(act, {"accion": "estado_anadir", "combatiente": self.orc.pk, "efecto": burning.pk,
                                          "rondas": 2}, **AJAX)
        self.assertEqual(response.json()["msg"], f"{self.orc.display_name}: Quemado durante 2 rondas.")
        self.client.post(act, {"accion": "estado_anadir", "combatiente": self.orc.pk, "efecto": burning.pk, "rondas": 1}, **AJAX)
        row = ActiveEffect.objects.get(character=self.orc.character, effect=burning)  # not doubled; the longer stays
        self.assertEqual(row.remaining_turns, 2)
        self.assertIn("Elige un estado", self.client.post(act, {"accion": "estado_anadir", "combatiente": self.orc.pk,
                                                                "efecto": ""}, **AJAX).json()["msg"])
        # The list offers states, not the traits of weapons and armor.
        conditions = self.client.get(self.url("turns")).context["conditions"]
        self.assertIn(burning, conditions)
        self.assertFalse([e for e in conditions if e.name.isupper()])
        # Everyone sees it burn; only the master, how long, and the × that puts it out.
        html = self.player().get(self.url("turns"), **AJAX).json()["html"]
        card = html[html.index(f'id="combatiente-{self.orc.pk}"'):html.index("</article>", html.index(f'id="combatiente-{self.orc.pk}"'))]
        self.assertIn('class="fx fx-quemado"', card)
        self.assertIn("Quemado", card)
        self.assertNotIn("estado_quitar", card)
        self.assertNotIn('name="efecto"', card)
        self.assertEqual(self.player().post(act, {"accion": "estado_anadir", "combatiente": self.orc.pk,
                                                  "efecto": burning.pk}, **AJAX).status_code, 403)
        self.client.force_login(self.carlos)
        html = self.client.get(self.url("turns"), **AJAX).json()["html"]
        self.assertIn(f'name="estado" value="{row.pk}"', html)
        self.client.post(act, {"accion": "estado_quitar", "combatiente": self.orc.pk, "estado": row.pk}, **AJAX)
        self.assertFalse(ActiveEffect.objects.filter(pk=row.pk).exists())
        # A player puts states on their own character.
        mine = Combatant.objects.get(encounter=self.encounter, character__player=self.lucia)
        self.player().post(act, {"accion": "estado_anadir", "combatiente": mine.pk, "efecto": burning.pk}, **AJAX)
        self.assertTrue(ActiveEffect.objects.filter(character=mine.character, effect=burning).exists())

    def test_exhaustion_adds_up_a_drop_a_level_and_kills_at_six(self):
        tired = Effect.objects.get(name="Cansancio", campaign__isnull=True)
        mine = Combatant.objects.get(encounter=self.encounter, character__player=self.lucia)
        act = self.url("turns_action")
        self.client.force_login(self.carlos)
        msg = self.client.post(act, {"accion": "estado_anadir", "combatiente": mine.pk, "efecto": tired.pk}, **AJAX).json()["msg"]
        self.assertEqual(msg, f"{mine.display_name}: Cansancio nivel 1 de 5.")
        self.client.post(act, {"accion": "estado_anadir", "combatiente": mine.pk, "efecto": tired.pk, "intensidad": 2}, **AJAX)
        row = ActiveEffect.objects.get(character=mine.character, effect=tired)
        self.assertEqual(row.value, 3)  # it adds up
        html = self.client.get(self.url("turns"), **AJAX).json()["html"]
        card = html[html.index(f'id="combatiente-{mine.pk}"'):html.index("</article>", html.index(f'id="combatiente-{mine.pk}"'))]
        self.assertIn('class="fx fx-cansancio"', card)
        self.assertIn("fx/cansancio-3.gif", card)
        msg = self.client.post(act, {"accion": "estado_anadir", "combatiente": mine.pk, "efecto": tired.pk,
                                     "intensidad": 5}, **AJAX).json()["msg"]
        self.assertEqual(msg, f"{mine.display_name}: Cansancio nivel 6. ¡Muere de agotamiento!")
        mine.character.refresh_from_db()
        self.assertTrue(mine.character.dead)
        self.assertEqual(ActiveEffect.objects.get(pk=row.pk).value, 6)

    def test_an_enemy_without_a_sheet_suffers_states_too(self):
        self.client.force_login(self.carlos)
        act = self.url("turns_action")
        self.client.post(act, {"accion": "anadir", "nombre": "Bandido", "vida": 12}, **AJAX)
        bandit = Combatant.objects.get(encounter=self.encounter, name="Bandido")
        frozen = Effect.objects.get(name="Congelado")
        self.client.post(act, {"accion": "estado_anadir", "combatiente": bandit.pk, "efecto": frozen.pk, "rondas": 1}, **AJAX)
        self.assertEqual(bandit.effects.get().effect, frozen)
        self.assertIn('class="fx fx-helado"', self.client.get(self.url("turns"), **AJAX).json()["html"])
        self.client.post(act, {"accion": "ronda"}, **AJAX)  # its round is over: it thaws
        self.assertFalse(bandit.effects.exists())

    def test_only_the_master_sees_the_numbers_of_the_enemy_side(self):
        # Two party members turned against the group: hers and another player's.
        mine = Combatant.objects.get(encounter=self.encounter, character__player=self.lucia)
        other = (Combatant.objects.filter(encounter=self.encounter, character__is_npc=False)
                 .exclude(character__player=self.lucia).first())
        Combatant.objects.filter(pk__in=[mine.pk, other.pk]).update(side=Combatant.Side.ENEMIGOS)
        html = self.player().get(self.url("turns"), **AJAX).json()["html"]
        for value in ("vida", "ap"):
            self.assertNotIn(f'data-valor="{value}-{other.pk}"', html)
        self.assertIn(f'data-valor="vida-{mine.pk}"', html)  # her own character, wherever it stands
        self.client.force_login(self.carlos)
        self.assertIn(f'data-valor="vida-{other.pk}"', self.client.get(self.url("turns"), **AJAX).json()["html"])


class CardTouchTests(DemoData):
    """What a fight's card lets touch at once (cards.js): the − and + of its dials, pressed many times or held, go in
    one request; a state's rounds and intensity change from its tag; its states carry an icon, and the box that puts one
    on has them all; the numbers it carries for the animations are only for whoever sees them."""

    def setUp(self):
        Encounter.objects.filter(campaign=self.corona, active=True).update(by_sides=False)
        self.encounter = Encounter.objects.get(campaign=self.corona, active=True)
        self.orc = Combatant.objects.filter(encounter=self.encounter, character__is_npc=True).first()
        self.mine = Combatant.objects.get(encounter=self.encounter, character__player=self.lucia)
        self.act = self.url("turns_action")

    def card(self, html, combatant):
        start = html.index(f'<details id="combatiente-{combatant.pk}"')
        return html[start:html.index("</article>", start)]

    def test_the_presses_of_a_dial_go_together(self):
        hero = self.mine.character
        Character.objects.filter(pk=hero.pk).update(temp_hp=hero.hp, temp_ap=0)
        self.client.force_login(self.carlos)
        self.client.post(self.act, {"accion": "vida_menos", "combatiente": self.mine.pk, "pasos": 5}, **AJAX)
        hero.refresh_from_db()
        self.assertEqual(hero.temp_hp, hero.hp - 5)
        # The damage's box may hold a number meanwhile: it is not the presses.
        self.client.post(self.act, {"accion": "vida_mas", "combatiente": self.mine.pk, "cantidad": 40, "pasos": 2}, **AJAX)
        hero.refresh_from_db()
        self.assertEqual(hero.temp_hp, hero.hp - 3)
        for steps in ("", "muchos", "0", "-4"):  # none, or nonsense: one
            self.client.post(self.act, {"accion": "vida_menos", "combatiente": self.mine.pk, "pasos": steps}, **AJAX)
        hero.refresh_from_db()
        self.assertEqual(hero.temp_hp, hero.hp - 7)
        self.client.post(self.act, {"accion": "vida_mas", "combatiente": self.mine.pk, "pasos": 10 ** 6}, **AJAX)
        hero.refresh_from_db()
        self.assertEqual(hero.temp_hp, hero.hp)  # never over its maximum
        self.client.post(self.act, {"accion": "ap_mas", "combatiente": self.mine.pk, "pasos": 999}, **AJAX)
        hero.refresh_from_db()
        self.assertEqual(hero.temp_ap, hero.max_ap)
        # A player presses those of their own character, not those of an enemy.
        self.assertEqual(self.player().post(self.act, {"accion": "vida_menos", "combatiente": self.mine.pk, "pasos": 2},
                                            **AJAX).status_code, 200)
        self.assertEqual(self.player().post(self.act, {"accion": "vida_menos", "combatiente": self.orc.pk, "pasos": 2},
                                            **AJAX).status_code, 403)

    def test_a_states_rounds_and_intensity_change_from_its_tag(self):
        burning = Effect.objects.get(name="Quemado")
        self.client.force_login(self.carlos)
        self.client.post(self.act, {"accion": "estado_anadir", "combatiente": self.orc.pk, "efecto": burning.pk,
                                    "rondas": 2}, **AJAX)
        row = ActiveEffect.objects.get(character=self.orc.character, effect=burning)
        change = {"accion": "estado_cambiar", "combatiente": self.orc.pk, "estado": row.pk}
        msg = self.client.post(self.act, {**change, "rondas": 5, "intensidad": 3}, **AJAX).json()["msg"]
        self.assertEqual(msg, f"{self.orc.display_name}: Quemado 3, 5 rondas.")
        row.refresh_from_db()
        self.assertEqual((row.remaining_turns, row.value), (5, 3))
        self.client.post(self.act, {**change, "rondas": 500, "intensidad": ""}, **AJAX)  # as long as it may; no intensity
        row.refresh_from_db()
        self.assertEqual((row.remaining_turns, row.value), (99, None))
        self.client.post(self.act, {**change, "rondas": 2}, **AJAX)  # only its rounds: the rest as it was
        row.refresh_from_db()
        self.assertEqual((row.remaining_turns, row.value), (2, None))
        self.assertTrue(self.client.post(self.act, change, **AJAX).json()["error"])
        # The tag shows what it does and, for the master, what can change.
        card = self.card(self.client.get(self.url("turns"), **AJAX).json()["html"], self.orc)
        self.assertIn(f'data-estado="{row.pk}" data-rondas="2" data-tocar', card)
        self.assertIn("data-estado-abrir", card)
        # A player sees it, without its rounds, and cannot change it.
        card = self.card(self.player().get(self.url("turns"), **AJAX).json()["html"], self.orc)
        self.assertIn(f'data-estado="{row.pk}">', card)
        self.assertEqual(self.player().post(self.act, {**change, "rondas": 1}, **AJAX).status_code, 403)

    def test_exhaustion_changed_from_its_tag_is_its_level(self):
        tired = Effect.objects.get(name="Cansancio", campaign__isnull=True)
        self.client.force_login(self.carlos)
        self.client.post(self.act, {"accion": "estado_anadir", "combatiente": self.mine.pk, "efecto": tired.pk}, **AJAX)
        row = ActiveEffect.objects.get(character=self.mine.character, effect=tired)
        change = {"accion": "estado_cambiar", "combatiente": self.mine.pk, "estado": row.pk}
        name = self.mine.display_name
        self.assertEqual(self.client.post(self.act, {**change, "intensidad": 4}, **AJAX).json()["msg"],
                         f"{name}: Cansancio nivel 4 de 5.")
        self.assertEqual(self.client.post(self.act, {**change, "intensidad": ""}, **AJAX).json()["msg"],
                         f"{name}: Cansancio nivel 1 de 5.")  # a level, never none
        self.assertEqual(self.client.post(self.act, {**change, "intensidad": 9}, **AJAX).json()["msg"],
                         f"{name}: Cansancio nivel 6. ¡Muere de agotamiento!")
        self.mine.character.refresh_from_db()
        self.assertTrue(self.mine.character.dead)

    def test_states_have_icons_and_the_box_to_put_one_has_them_all(self):
        from . import fx
        self.assertEqual(fx.icon_for("Quemado", "quemado"), "🔥")
        self.assertEqual(fx.icon_for("Agarrado", "atado"), "✊")  # by its name first: Atado shares its GIF
        self.assertEqual(fx.icon_for("Maldición antigua", ""), "")
        burning = Effect.objects.get(name="Quemado")
        self.client.force_login(self.carlos)
        self.client.post(self.act, {"accion": "estado_anadir", "combatiente": self.orc.pk, "efecto": burning.pk}, **AJAX)
        html = self.client.get(self.url("turns"), **AJAX).json()["html"]
        card = self.card(html, self.orc)
        self.assertIn('class="icono-estado tono-quemado"', card)  # on the tile
        self.assertIn('<span class="estado-signo" aria-hidden="true">🔥</span>', card)  # on its tag
        self.assertIn(f'data-poner-estado="{self.orc.pk}"', card)
        start = html.index('<script id="estados-datos" type="application/json">')
        data = json.loads(html[html.index(">", start) + 1:html.index("</script>", start)])
        self.assertIn({"pk": burning.pk, "name": "Quemado", "kind": "quemado", "icon": "🔥", "levels": False}, data)
        self.assertTrue(any(s["levels"] for s in data if s["name"] == "Cansancio"))

    def test_the_numbers_a_card_carries_are_for_whoever_sees_them(self):
        self.client.force_login(self.carlos)
        card = self.card(self.client.get(self.url("turns"), **AJAX).json()["html"], self.orc)
        self.assertIn(f'data-vida="{self.orc.current_hp}"', card)
        self.assertIn('class="gema gema-vida', card)
        self.assertIn("data-diales", card)
        card = self.card(self.player().get(self.url("turns"), **AJAX).json()["html"], self.orc)
        self.assertIn('data-herida="', card)  # the wound everyone sees
        for secret in ("data-vida=", "data-ap=", "gema-vida", "dial-cifra", "data-max="):
            self.assertNotIn(secret, card)
        mine = self.card(self.player().get(self.url("turns"), **AJAX).json()["html"], self.mine)
        self.assertIn("data-diales", mine)


class SideTurnsTests(DemoData):
    """Aegis fights go by sides (game rule 22): the side of the highest initiative plays its whole phase first, then the
    other side. Here each side plays one by one (`side_modes`), its fighters in the order the table decides as it goes;
    in block (the Aegis default) see BlockTurnsTests. The demo fight: Kaida 19, Saqueador orco 1 15, Brom 12, Aria 10
    and Saqueador orco 2 6, Kaida's turn."""

    ONE_BY_ONE = {key: "individual" for key in ("grupo", "enemigos", "bando-3", "bando-4", "bando-5", "bando-6")}

    def setUp(self):
        Encounter.objects.filter(campaign=self.corona, active=True).update(side_modes=self.ONE_BY_ONE)
        self.encounter = Encounter.objects.get(campaign=self.corona, active=True)
        fighters = {c.display_name: c for c in self.encounter.combatants.select_related("character")}
        self.kaida, self.brom, self.aria = fighters["Kaida"], fighters["Brom"], fighters["Aria"]
        self.orc1, self.orc2 = fighters["Saqueador orco 1"], fighters["Saqueador orco 2"]
        self.client.force_login(self.carlos)

    def act(self, client=None, **data):
        return (client or self.client).post(self.url("turns_action"), data, **AJAX)

    def actor(self):
        self.encounter.refresh_from_db()
        return list(self.encounter.combatants.all())[self.encounter.turn_index]

    def test_an_aegis_fight_goes_by_sides_and_an_srd_one_one_by_one(self):
        self.assertTrue(self.encounter.by_sides)  # the demo plays with Aegis
        self.act(accion="terminar")
        self.act(accion="empezar")
        self.assertTrue(Encounter.objects.get(campaign=self.corona, active=True).by_sides)
        self.act(accion="terminar")
        Campaign.objects.filter(pk=self.corona.pk).update(ruleset=rules.SRD)
        self.act(accion="empezar")
        fight = Encounter.objects.get(campaign=self.corona, active=True)
        self.assertFalse(fight.by_sides)
        # The master changes it during the fight; players cannot.
        self.assertEqual(self.act(self.player(), accion="modo", modo="bandos").status_code, 403)
        self.client.force_login(self.carlos)
        self.assertIn("por bandos", self.act(accion="modo", modo="bandos").json()["msg"])
        fight.refresh_from_db()
        self.assertTrue(fight.by_sides)

    def test_the_side_of_the_highest_initiative_attacks_first(self):
        context = self.client.get(self.url("turns")).context
        self.assertEqual((context["first_side"], context["first_auto"]), ("grupo", True))
        # Played by sides: the party in the order of the fight, then the enemies.
        self.assertEqual([r["c"] for r in context["rows"]], [self.kaida, self.brom, self.aria, self.orc1, self.orc2])
        self.assertEqual([r["c"] for r in context["actor_rows"]], [self.kaida])
        self.assertEqual(context["waiting_names"], "Brom, Aria")
        self.assertEqual(context["after_label"], "los enemigos")
        page = self.client.get(self.url("turns")).content.decode()
        self.assertIn('<b data-valor="fase">Turno del grupo</b>', page)
        self.assertIn('class="pista-cambio"', page)  # a line between the two sides in the order strip
        # An orc gets the best initiative while nobody has acted yet: the enemies start, and the first of them acts.
        self.act(accion="iniciativa", combatiente=self.orc2.pk, valor=25)
        context = self.client.get(self.url("turns")).context
        self.assertEqual(context["first_side"], "enemigos")
        self.assertEqual([r["c"] for r in context["rows"]], [self.orc1, self.orc2, self.kaida, self.brom, self.aria])
        self.assertEqual(self.actor(), self.orc1)
        self.assertEqual(context["after_label"], "el grupo")

    def test_the_master_chooses_which_side_attacks_first(self):
        response = self.act(accion="primero", bando="enemigos")
        self.assertEqual(response.json()["msg"], "Atacan primero los enemigos.")
        self.encounter.refresh_from_db()
        self.assertEqual(self.encounter.first_side, "enemigos")
        self.assertEqual(self.actor(), self.orc1)  # nobody had acted: the turn goes to the side that starts
        context = self.client.get(self.url("turns")).context
        self.assertEqual((context["first_side"], context["first_auto"]), ("enemigos", False))
        # Back to the initiative.
        self.assertEqual(self.act(accion="primero", bando="").json()["msg"], "Ataca primero el grupo, por la iniciativa más alta.")
        self.assertEqual(self.actor(), self.kaida)
        self.assertEqual(self.act(self.player(), accion="primero", bando="enemigos").status_code, 403)

    def test_a_side_plays_its_whole_phase_in_the_order_the_table_decides(self):
        # Aria goes first, on the fly; then «Siguiente» goes on with whoever of the party has not acted.
        self.assertEqual(self.act(accion="turno", combatiente=self.aria.pk).json()["msg"], "Turno de Aria.")
        self.assertEqual(self.act(accion="siguiente").json()["msg"], "Turno de Kaida.")
        html = self.client.get(self.url("turns"), **AJAX).json()["html"]
        card = html[html.index(f'id="combatiente-{self.aria.pk}"'):]
        self.assertIn('class="carta hecha lado-grupo"', card[:80])
        self.assertIn("Ya actuó", card[:card.index("</summary>")])
        self.assertEqual(self.act(accion="siguiente").json()["msg"], "Turno de Brom.")
        # The party has played its phase: the enemies'.
        self.assertEqual(self.act(accion="siguiente").json()["msg"], "Turno de los enemigos: Saqueador orco 1.")
        self.assertEqual(self.act(accion="siguiente").json()["msg"], "Turno de Saqueador orco 2.")
        self.assertEqual(set(Combatant.objects.filter(encounter=self.encounter, acted=True)),
                         {self.kaida, self.brom, self.aria, self.orc1})
        # Everyone has acted: a new round, and the party starts again.
        self.assertEqual(self.act(accion="siguiente").json()["msg"], "Ronda 3. Turno del grupo: Kaida.")
        self.assertFalse(Combatant.objects.filter(encounter=self.encounter, acted=True).exists())
        self.encounter.refresh_from_db()
        self.assertEqual(self.encounter.round, 3)

    def test_siguiente_passes_by_who_is_out_of_the_fight(self):
        Character.objects.filter(pk=self.orc2.character_id).update(dead=True, temp_hp=0)
        for name in ("Brom", "Aria", "Saqueador orco 1"):
            self.assertIn(name, self.act(accion="siguiente").json()["msg"])
        self.assertEqual(self.act(accion="siguiente").json()["msg"], "Ronda 3. Turno del grupo: Kaida.")
        # The master can still give it the turn.
        self.assertEqual(self.act(accion="turno", combatiente=self.orc2.pk).json()["msg"], "Turno de Saqueador orco 2.")

    def test_cards_move_within_their_side(self):
        self.act(accion="antes", combatiente=self.orc1.pk)  # the first enemy cannot go before the party
        self.act(accion="despues", combatiente=self.aria.pk)  # nor the last of the party after the enemies
        self.assertEqual(list(self.encounter.combatants.all()), [self.kaida, self.brom, self.aria, self.orc1, self.orc2])
        self.act(accion="antes", combatiente=self.aria.pk)
        self.assertEqual(list(self.encounter.combatants.all()), [self.kaida, self.aria, self.brom, self.orc1, self.orc2])
        self.assertEqual(self.actor(), self.kaida)  # whoever has the turn keeps it
        context = self.client.get(self.url("turns")).context
        rows = {r["c"]: r for r in context["rows"]}
        self.assertTrue(rows[self.orc1]["first"] and rows[self.brom]["last"])

    def test_the_free_actions_are_only_a_reminder_when_every_side_plays_in_block(self):
        context = self.client.get(self.url("turns")).context
        self.assertFalse(context["free_reminder"])  # one by one: no reminder
        self.assertNotIn("Recordatorio: acciones gratis", self.client.get(self.url("turns")).content.decode())
        Encounter.objects.filter(pk=self.encounter.pk).update(side_modes={})
        context = self.client.get(self.url("turns")).context
        self.assertTrue(context["free_reminder"])
        self.assertEqual([(f["name"], f["free"]) for f in context["free_leaders"]], [("Kaida", 2), ("Saqueador orco 1", 1)])
        html = self.player().get(self.url("turns"), **AJAX).json()["html"]
        self.assertIn("Recordatorio: acciones gratis", html)
        self.assertNotIn("Usar una", html)  # no tokens to spend on the cards any more

    def test_players_see_the_phase_and_who_attacks_first(self):
        html = self.player().get(self.url("turns"), **AJAX).json()["html"]
        self.assertIn("Turno del grupo", html)
        self.assertIn("Le toca a tu bando", html)  # Aria has not acted yet
        self.assertIn('<b data-valor="primero">El grupo</b>', html)
        self.assertNotIn('value="primero"', html)  # the master's buttons
        self.assertNotIn('name="modo"', html)


class BlockTurnsTests(DemoData):
    """Game rule 22 in block (what an Aegis fight starts with) and game rule 31: a side in block acts at once, with no
    numbers on its pictures; the party one by one and the enemies in block; the order strip dragged; the states that take
    their toll at the start of each activation; the master's own states with a GIF of the library; «Pifia» and «Crítico»;
    a hidden character in a fight. (The demo fight, round 2: Kaida 19, Saqueador orco 1 15, Brom 12, Aria 10 and
    Saqueador orco 2 6, Kaida's turn.)"""

    def setUp(self):
        self.encounter = Encounter.objects.get(campaign=self.corona, active=True)
        fighters = {c.display_name: c for c in self.encounter.combatants.select_related("character")}
        self.kaida, self.brom, self.aria = fighters["Kaida"], fighters["Brom"], fighters["Aria"]
        self.orc1, self.orc2 = fighters["Saqueador orco 1"], fighters["Saqueador orco 2"]
        self.client.force_login(self.carlos)

    act, actor = SideTurnsTests.act, SideTurnsTests.actor

    def html(self, client=None):
        return (client or self.client).get(self.url("turns"), **AJAX).json()["html"]

    def test_a_side_in_block_acts_at_once_with_no_numbers(self):
        context = self.client.get(self.url("turns")).context
        self.assertEqual((context["mode"], context["block_phase"], context["actor_names"]), ("bandos", True, "El grupo"))
        self.assertEqual([r["c"] for r in context["actor_rows"]], [self.kaida, self.brom, self.aria])
        self.assertTrue(all(r["position"] is None for r in context["rows"]))
        html = self.html()
        self.assertNotIn('class="carta-orden"', html)
        self.assertNotIn('class="pista-ini"', html)
        self.assertIn("Ha actuado: siguiente bando", html)
        self.assertIn('class="bando grupo juega en-bloque"', html)
        self.assertEqual(self.act(accion="siguiente").json()["msg"], "El grupo ha actuado. Turno de los enemigos.")
        self.assertEqual(set(Combatant.objects.filter(encounter=self.encounter, acted=True)), {self.kaida, self.brom, self.aria})
        self.assertEqual(self.act(accion="siguiente").json()["msg"], "Los enemigos han actuado. Ronda 3. Turno del grupo.")
        # «Le toca» to one of a side in block gives the turn to its whole side.
        self.assertEqual(self.act(accion="turno", combatiente=self.orc2.pk).json()["msg"], "Turno de los enemigos.")
        self.assertEqual(self.actor(), self.orc1)

    def test_the_party_one_by_one_and_the_enemies_in_block(self):
        self.assertEqual(self.act(accion="modo", modo="mixto").json()["msg"],
                         "El grupo actúa uno a uno y los demás bandos, en bloque.")
        self.assertEqual(self.act(accion="siguiente").json()["msg"], "Turno de Brom.")
        self.assertEqual(self.act(accion="siguiente").json()["msg"], "Turno de Aria.")
        self.assertEqual(self.act(accion="siguiente").json()["msg"], "Turno de los enemigos.")
        context = self.client.get(self.url("turns")).context
        self.assertEqual([r["position"] for r in context["party_rows"]], [1, 2, 3])
        self.assertEqual([r["position"] for r in context["enemy_rows"]], [None, None])
        # Each side its own way, from its header; and one by one as in D&D.
        self.act(accion="modo_bando", bando="enemigos", valor="individual")
        self.encounter.refresh_from_db()
        self.assertEqual(self.encounter.side_modes, {"grupo": "individual", "enemigos": "individual"})
        self.assertEqual(self.client.get(self.url("turns")).context["mode"], "otro")
        self.act(accion="modo", modo="uno")
        self.encounter.refresh_from_db()
        self.assertFalse(self.encounter.by_sides)
        self.assertEqual(self.act(self.player(), accion="modo_bando", bando="grupo", valor="bloque").status_code, 403)

    def test_the_order_strip_is_dragged_within_a_side(self):
        Encounter.objects.filter(pk=self.encounter.pk).update(side_modes=SideTurnsTests.ONE_BY_ONE)
        self.assertIn("nuevo puesto", self.act(accion="mover", combatiente=self.aria.pk, antes_de=self.kaida.pk).json()["msg"])
        self.assertEqual(list(self.encounter.combatants.all()), [self.aria, self.kaida, self.brom, self.orc1, self.orc2])
        self.assertEqual(self.actor(), self.kaida)  # whoever has the turn keeps it
        # Dropped on the other side, it goes to the end of its own; without a place, to the end too.
        self.act(accion="mover", combatiente=self.aria.pk, antes_de=self.orc1.pk)
        self.assertEqual(list(self.encounter.combatants.all()), [self.kaida, self.brom, self.aria, self.orc1, self.orc2])
        self.act(accion="mover", combatiente=self.orc1.pk, antes_de="")
        self.assertEqual(list(self.encounter.combatants.all()), [self.kaida, self.brom, self.aria, self.orc2, self.orc1])
        self.assertIn("data-pista-mover", self.html())
        self.assertNotIn("data-pista-mover", self.html(self.player()))
        self.assertEqual(self.act(accion="mover", combatiente=self.aria.pk, antes_de=self.kaida.pk).status_code, 403)

    def test_a_state_takes_its_toll_at_the_start_of_each_activation_once_a_round(self):
        brom = self.brom.character
        add_condition(Effect.objects.get(name="Sangrando", campaign__isnull=True), 3, character=brom, value=3)
        add_condition(Effect.objects.get(name="Quemado", campaign__isnull=True), 3, character=self.orc1.character)
        before = brom.temp_hp
        orc_before = self.orc1.character.temp_hp
        msg = self.act(accion="siguiente").json()["msg"]  # the party has acted: the enemies' phase starts
        self.assertIn("Quemado: Saqueador orco 1 pierde", msg)
        self.assertLess(Character.objects.get(pk=self.orc1.character_id).temp_hp, orc_before)
        msg = self.act(accion="siguiente").json()["msg"]  # a new round: the party's phase
        self.assertIn(f"Sangrando: Brom pierde 3 de vida ({before} → {before - 3})", msg)
        # Given the turn again in the same round, it does not take it twice.
        self.act(accion="turno", combatiente=self.kaida.pk)
        self.assertEqual(Character.objects.get(pk=brom.pk).temp_hp, before - 3)
        # Its rounds run out with the rounds (one went with the new round).
        self.assertEqual(ActiveEffect.objects.get(character=brom).remaining_turns, 2)
        self.assertIn("Sangrando 3", self.html())

    def test_the_master_makes_states_of_their_own_with_a_gif(self):
        msg = self.act(accion="estado_crear", nombre="Sangrado maldito", dano="1d4+1", gif="sangrado", ignora_ap="1",
                       descripcion="No cierra.").json()["msg"]
        self.assertIn("Nuevo estado: Sangrado maldito", msg)
        mine = Effect.objects.get(name="Sangrado maldito")
        self.assertEqual((mine.campaign, mine.gif, mine.tick_dice, mine.tick_ignores_ap), (self.corona, "sangrado", "1d4+1", True))
        self.assertIn(mine, Effect.objects.conditions(self.corona))
        self.assertNotIn(mine, Effect.objects.conditions())  # only in its campaign
        self.assertTrue(self.act(accion="estado_crear", nombre="Otro", dano="mucho", gif="quemado").json()["error"])
        self.assertTrue(self.act(accion="estado_crear", nombre="Otro", gif="nada").json()["error"])
        self.assertTrue(self.act(accion="estado_crear", nombre="Quemado", gif="quemado").json()["error"])
        self.act(accion="estado_anadir", combatiente=self.kaida.pk, efecto=mine.pk, rondas=2)
        html = self.html()
        self.assertIn('class="fx fx-sangrado"', html)
        self.assertIn("fx/sangrado.gif", html)
        self.assertIn("Estados propios", html)
        self.assertEqual(self.act(self.player(), accion="estado_crear", nombre="X", gif="quemado").status_code, 403)
        self.client.force_login(self.carlos)
        self.act(accion="estado_borrar", efecto=mine.pk)
        self.assertFalse(Effect.objects.filter(pk=mine.pk).exists())

    def test_pifia_and_critico_play_on_every_screen_while_fresh(self):
        self.assertEqual(self.act(accion="critico", combatiente=self.orc1.pk).json()["msg"], "¡Crítico de Saqueador orco 1!")
        self.assertEqual(self.act(accion="pifia", combatiente=self.kaida.pk).json()["msg"], "¡Pifia de Kaida!")
        self.assertIn('class="destello-boton', self.html())
        html = self.html(self.player())
        self.assertIn('data-tipo="critico"', html)
        self.assertIn("fx/sudor.gif", html)
        self.assertNotIn('class="destello-boton', html)  # the buttons are the master's
        Combatant.objects.filter(encounter=self.encounter).update(flash_at=timezone.now() - datetime.timedelta(seconds=30))
        self.assertNotIn("data-destello", self.html(self.player()))
        self.assertEqual(self.act(accion="pifia", combatiente=self.kaida.pk).status_code, 403)

    def test_a_hidden_character_is_a_silhouette_for_the_players_until_revealed(self):
        Character.objects.filter(pk=self.kaida.character_id).update(hidden=True)
        html = self.html(self.player())  # Lucía plays Aria, not Kaida
        self.assertIn("???", html)
        self.assertNotIn("Kaida", html)
        self.assertIn("silueta", html)
        self.client.force_login(self.carlos)
        html = self.html()
        self.assertIn('class="silueta-signo"', html)  # the master sees what the players see
        self.assertIn('value="revelar"', html)
        self.assertIn("se revela", self.act(accion="revelar", combatiente=self.kaida.pk).json()["msg"])
        self.assertFalse(Character.objects.get(pk=self.kaida.character_id).hidden)
        # Her own player sees her as she is.
        Character.objects.filter(pk=self.kaida.character_id).update(hidden=True)
        ane = self.client_class()
        ane.force_login(User.objects.get(username="ane"))
        self.assertIn("Kaida", self.html(ane))

    def test_a_player_sees_what_their_character_suffers_at_the_top(self):
        aria = Character.objects.get(pk=self.aria.character_id)
        add_condition(Effect.objects.get(name="Quemado", campaign__isnull=True), 2, character=aria)
        page = self.player().get(self.url("home")).content.decode()
        self.assertIn("Aria sufre Quemado", page)
        self.assertIn("Pierde 1d6 de vida al empezar cada activación", page)
        self.assertIn("Aria sufre Quemado", self.html(self.player()))
        self.client.force_login(self.carlos)
        self.assertNotIn("sufre Quemado", self.client.get(self.url("home")).content.decode())

    def test_every_state_of_the_library_has_its_gifs(self):
        from . import fx
        from .views_turns import effect_kind
        for name, _ in fx.all_files():
            self.assertTrue((Path(__file__).parent / "static" / "fx" / f"{name}.gif").is_file(), name)
        self.assertEqual([effect_kind(n) for n in ("Electrificado", "Confundido", "Envenenado", "Ensordecido")],
                         ["electrificado", "confundido", "envenenado", ""])
        self.assertEqual([effect_kind(n) for n in ("Ralentizado", "Drenado mágico", "Cansancio")],
                         ["ralentizado", "drenado", "cansancio"])
        # Cansancio: a GIF for each level, with as many sweat drops; past the last, the last.
        self.assertEqual([fx.layers("cansancio", n)[0]["src"].rsplit("/", 1)[-1] for n in (None, 3, 9)],
                         ["cansancio-1.gif", "cansancio-3.gif", "cansancio-5.gif"])
        self.assertEqual(effect_kind("Algo raro", "helado"), "helado")


@almacen_temporal()
class SilhouetteTests(DemoData):
    """A character hidden from the players shows in a fight as a silhouette made from its portrait (silueta.py): the
    figure in solid black over a dark scene, with a white «?»; its real portrait never reaches the players."""

    def portrait(self):
        """A figure on a plain background: a dark ellipse in the middle of a light picture."""
        import io
        from django.core.files.uploadedfile import SimpleUploadedFile
        from PIL import Image, ImageDraw
        img = Image.new("RGB", (300, 400), "#D8D2C0")
        ImageDraw.Draw(img).ellipse((90, 60, 210, 390), fill="#7A3020")
        buffer = io.BytesIO()
        img.save(buffer, "PNG")
        self.client.force_login(self.carlos)
        return self.client.post("/almacen/subir/", {"archivo": SimpleUploadedFile("kaida.png", buffer.getvalue(),
                                                                                  content_type="image/png")}).json()["url"]

    def test_a_hidden_character_is_a_silhouette_with_a_question_mark(self):
        from . import silueta
        kaida = Character.objects.get(name="Kaida")
        kaida.portrait = self.portrait() + "#encuadre=50,20,1"
        kaida.save()
        self.client.post(self.url("character_settings", kaida.pk), {"oculto": ["0", "1"]}, **AJAX)
        kaida.refresh_from_db()
        self.assertTrue(kaida.hidden)
        self.assertTrue(kaida.silhouette.endswith("#encuadre=50,20,1"))  # made when hidden, with the same framing
        self.assertEqual(kaida.silhouette_source, kaida.portrait)
        self.assertEqual(silueta.silhouette_of(kaida), kaida.silhouette)  # not made again
        html = self.player().get(self.url("turns"), **AJAX).json()["html"]
        self.assertIn("silueta con-silueta", html)
        self.assertIn('class="silueta-signo"', html)
        self.assertIn(kaida.silhouette.split("#")[0], html)
        self.assertNotIn(kaida.portrait.split("#")[0], html)
        # The silhouette: dark, with the figure black and its rim lit.
        from almacen.models import Objeto
        from almacen.servicios import id_de_url
        from PIL import Image
        picture = Image.open(Objeto.objects.get(pk=id_de_url(kaida.silhouette)).ruta_absoluta).convert("L")
        self.assertLess(picture.getpixel((150, 250)), 30)   # inside the figure
        self.assertLess(picture.getpixel((20, 20)), 80)     # the scene, darkened
        # A new portrait, a new silhouette.
        kaida.portrait = kaida.portrait.replace("#encuadre=50,20,1", "#encuadre=40,10,1.2")
        kaida.save()
        self.assertTrue(silueta.silhouette_of(kaida).endswith("#encuadre=40,10,1.2"))

    def test_the_master_traces_it_by_hand_when_the_automatic_one_misses(self):
        import base64
        import io
        from almacen.models import Objeto
        from almacen.servicios import id_de_url
        from PIL import Image, ImageDraw
        from . import silueta
        kaida = Character.objects.get(name="Kaida")
        kaida.portrait = self.portrait() + "#encuadre=50,20,1"
        kaida.save()
        self.client.post(self.url("character_settings", kaida.pk), {"oculto": ["0", "1"]}, **AJAX)
        editor = self.url("character_silhouette", kaida.pk)
        figure = self.url("character_silhouette_figure", kaida.pk)
        page = self.client.get(editor).content.decode()
        self.assertIn("data-silueta", page)
        self.assertIn(figure, page)
        self.assertEqual(self.client.get(figure)["X-Figura"], "automatica")
        # A figure where the automatic one is not: a box at the top left, white on black.
        mask = Image.new("RGB", (300, 400), "black")
        ImageDraw.Draw(mask).rectangle((20, 20, 100, 150), fill="white")
        buffer = io.BytesIO()
        mask.save(buffer, "PNG")
        data = "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode()
        back = self.url("turns")
        response = self.client.post(editor, {"figura": data, "next": back})
        self.assertRedirects(response, back, fetch_redirect_response=False)
        kaida.refresh_from_db()
        self.assertTrue(kaida.silhouette_source.startswith(silueta.TRACED))
        self.assertTrue(silueta.is_traced(kaida))
        self.assertTrue(kaida.silhouette.endswith("#encuadre=50,20,1"))
        picture = Image.open(Objeto.objects.get(pk=id_de_url(kaida.silhouette)).ruta_absoluta)
        self.assertEqual(picture.mode, "RGBA")
        self.assertEqual(picture.getpixel((50, 60))[3], silueta.TRACED_ALPHA)  # the figure traced
        self.assertEqual(picture.getpixel((150, 300))[3], 255)                 # not the automatic one
        self.assertLess(picture.convert("L").getpixel((50, 60)), 30)
        # The editor starts again from the one traced; the automatic one, if asked.
        response = self.client.get(figure)
        self.assertEqual(response["X-Figura"], "mano")
        traced = Image.open(io.BytesIO(response.content)).convert("L")
        self.assertEqual(traced.getpixel((50, 60)), 255)
        self.assertEqual(traced.getpixel((150, 300)), 0)
        self.assertEqual(self.client.get(figure + "?automatica=1")["X-Figura"], "automatica")
        # Framed again, it stays, with the new framing; the players see it.
        kaida.portrait = kaida.portrait.replace("#encuadre=50,20,1", "#encuadre=40,10,1.2")
        kaida.save()
        traced_url = kaida.silhouette.split("#")[0]
        self.assertEqual(silueta.silhouette_of(kaida), traced_url + "#encuadre=40,10,1.2")
        self.assertIn(traced_url, self.player().get(self.url("turns"), **AJAX).json()["html"])
        # Not for the players: neither the editor nor the figure (its picture is the portrait).
        self.assertEqual(self.client.get(editor).status_code, 403)
        self.assertEqual(self.client.get(figure).status_code, 403)
        self.assertEqual(self.client.post(editor, {"figura": data}).status_code, 403)
        # Back to the automatic one.
        self.client.force_login(self.carlos)
        self.client.post(editor, {"accion": "automatica"})
        kaida.refresh_from_db()
        self.assertFalse(silueta.is_traced(kaida))
        self.assertEqual(kaida.silhouette_source, kaida.portrait)
        self.assertNotEqual(kaida.silhouette.split("#")[0], traced_url)
        # Something that is not a figure: said, and nothing changes.
        response = self.client.post(editor, {"figura": "data:image/png;base64,no-es-esto", "next": back}, follow=True)
        self.assertContains(response, "No se pudo guardar la silueta")
        kaida.refresh_from_db()
        self.assertFalse(silueta.is_traced(kaida))

    def test_a_new_picture_forgets_the_one_traced(self):
        from . import silueta
        kaida = Character.objects.get(name="Kaida")
        kaida.portrait = self.portrait()
        kaida.save()
        self.client.post(self.url("character_settings", kaida.pk), {"oculto": ["0", "1"]}, **AJAX)
        kaida.refresh_from_db()
        silueta.trace(kaida, silueta.figure_png(kaida)[0])
        kaida.refresh_from_db()
        self.assertTrue(silueta.is_traced(kaida))
        kaida.portrait = self.portrait()  # another picture
        kaida.save()
        self.assertTrue(silueta.silhouette_of(kaida))
        kaida.refresh_from_db()
        self.assertFalse(silueta.is_traced(kaida))
        self.assertEqual(kaida.silhouette_source, kaida.portrait)

    def test_the_link_to_trace_it_is_on_hidden_ones_for_the_master(self):
        kaida = Character.objects.get(name="Kaida")
        kaida.portrait = self.portrait()
        kaida.save()
        self.client.post(self.url("character_settings", kaida.pk), {"oculto": ["0", "1"]}, **AJAX)
        editor = self.url("character_silhouette", kaida.pk)
        self.assertIn(editor, self.client.get(self.url("characters")).content.decode())
        self.assertIn(editor, self.client.get(self.url("turns"), **AJAX).json()["html"])
        self.assertNotIn(editor, self.player().get(self.url("turns"), **AJAX).json()["html"])


class PicturesRoutesWorldAndScenesTests(DemoData):

    """A character's subtitle and gallery (several portraits, each with its framing, and pictures of its story); an
    invisible stretch of the route; the places of the world menu by countries; writing in a scene as any of one's
    characters (a master, as anyone), Discord-like."""

    def test_the_subtitle_and_the_gallery_of_a_sheet(self):
        aria = Character.objects.get(name="Aria")
        self.client.force_login(self.lucia)
        url = self.url("sheet_action", aria.pk)
        self.client.post(url, {"accion": "notas", "notas": "", "subtitulo": "  La que nunca  falla  "}, **AJAX)
        aria.refresh_from_db()
        self.assertEqual(aria.subtitle, "La que nunca falla")
        self.assertIn("La que nunca falla", self.client.get(self.url("characters")).content.decode())
        aria.portrait = "https://ejemplo.org/aria.png#encuadre=50,20,1.2"
        aria.save()
        self.client.post(url, {"accion": "galeria_retrato", "imagen": "https://ejemplo.org/otra.png#encuadre=40,10,1.5"}, **AJAX)
        self.client.post(url, {"accion": "galeria_historia", "imagen": "https://ejemplo.org/aldea.png", "pie": "Su aldea"}, **AJAX)
        self.assertEqual(aria.images.filter(kind="retrato").count(), 2)  # the one it wears is kept there too
        other = aria.images.get(url__startswith="https://ejemplo.org/otra.png")
        self.client.post(url, {"accion": f"galeria_usar:{other.pk}"}, **AJAX)
        aria.refresh_from_db()
        self.assertEqual(aria.portrait, "https://ejemplo.org/otra.png#encuadre=40,10,1.5")  # with its own framing
        self.assertTrue(aria.images.filter(url="https://ejemplo.org/aria.png#encuadre=50,20,1.2").exists())
        response = self.client.post(url, {"accion": f"galeria_quitar:{other.pk}"}, **AJAX).json()
        self.assertTrue(response["error"])  # not the one it wears
        page = self.client.get(self.url("sheet", aria.pk) + "?tab=bio").content.decode()
        self.assertIn("Su aldea", page)
        self.assertIn('data-ver-imagen="https://ejemplo.org/otra.png#encuadre=40,10,1.5"', page)
        self.client.force_login(User.objects.get(username="iker"))  # another player cannot touch it
        self.assertEqual(self.client.post(url, {"accion": f"galeria_usar:{other.pk}"}, **AJAX).status_code, 403)

    def test_an_invisible_stretch_is_not_drawn(self):
        move = PartyMove.objects.filter(map__campaign=self.corona).select_related("map").last()
        self.client.force_login(self.carlos)
        self.client.post(self.url("map_move_color", move.pk), {"color": move.color.lower(), "invisible": ["0", "1"]}, **AJAX)
        move.refresh_from_db()
        self.assertTrue(move.invisible)
        page = self.player().get(self.url("map") + f"?mapa={move.map_id}").content.decode()
        self.assertNotIn(f'data-tramo="{move.pk}"', page)
        self.assertNotIn(f'data-flecha="{move.pk}"', page)
        self.client.force_login(self.carlos)
        page = self.client.get(self.url("map") + f"?mapa={move.map_id}&recorrido=1").content.decode()
        self.assertIn(f'class="ruta-tramo invisible" points', page)  # the master sees it faint, editing the route

    def test_the_places_go_by_countries(self):
        from .views_world import place_regions

        def node(pk, *children):
            return {"page": Page(pk=pk, title=str(pk)), "children": list(children), "here": False, "count": len(children)}
        world = node(1, node(2, node(21)), node(3, node(31), node(32)), node(4))
        sections = place_regions([world, node(5)])
        self.assertEqual(sections[0]["region"].pk, 1)
        self.assertEqual([c["page"].pk for c in sections[0]["countries"]], [2, 3])
        self.assertEqual([c["page"].pk for c in sections[0]["loose"]], [4])
        self.assertEqual([n["page"].pk for n in sections[1]["loose"]], [5])
        page = self.player().get(self.url("world") + "?cat=lugar").content.decode()
        self.assertIn('class="lore"', page)

    def test_a_scene_is_written_as_any_of_ones_characters(self):
        from .models import Scene
        from .views_diary import post_options, speaker_groups
        scene = Scene.objects.filter(campaign=self.corona, participants__player=self.lucia).first()
        mine = set(Character.objects.filter(campaigns=self.corona, player=self.lucia, status="aprobado").values_list("name", flat=True))
        self.assertEqual({name for _, name in post_options(self.corona, scene, self.lucia, False)}, mine)
        options = post_options(self.corona, scene, self.carlos, True)
        self.assertEqual(options[0], ("narrador", "Narrador"))
        groups = speaker_groups(self.corona, options)
        self.assertEqual([g["key"] for g in groups][:2], ["narrador", "grupo"])
        self.client.force_login(self.carlos)
        page = self.client.get(self.url("diary_scene", scene.pk)).content.decode()
        self.assertIn("data-hablante", page)
        self.assertIn('class="chat-mensajes', page)


class WorldSheetsTests(RulesData):
    """World pages and character sheets point to each other (Page.sheets): the page shows its sheets
    with their numbers (players only the party's), each sheet its pages under «En el mundo», and in
    the diary [[Name]] opens an NPC's sheet for masters."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.page = Page.objects.create(campaign=cls.campaign, title="Shogunato Takeda", category="faccion", revealed=True)
        cls.secret = Page.objects.create(campaign=cls.campaign, title="La red", category="faccion")

    def setUp(self):
        self.hero = self.character("Thalion", campaigns=[self.campaign])
        self.samurai = self.character("Samurái Takeda", campaigns=[self.campaign], player=None, is_npc=True,
                                      hp=45, temp_hp=45, ac=13)
        self.page.sheets.add(self.hero, self.samurai)
        self.secret.sheets.add(self.hero)

    def get(self, user, name, *args):
        self.client.force_login(user)
        return self.client.get(reverse(name, args=[self.campaign.pk, *args]))

    def test_the_page_shows_its_sheets_and_npcs_only_to_masters(self):
        npc_sheet = reverse("sheet", args=[self.campaign.pk, self.samurai.pk])
        page = self.get(self.master, "world_page", self.page.slug).content.decode()
        self.assertIn(npc_sheet, page)
        self.assertIn("PV 45 · CA 13 · AP 0", page)
        page = self.get(self.player, "world_page", self.page.slug).content.decode()
        self.assertNotIn(npc_sheet, page)
        self.assertIn(reverse("sheet", args=[self.campaign.pk, self.hero.pk]), page)

    def test_the_sheet_shows_its_pages_of_the_world(self):
        response = self.get(self.player, "sheet", self.hero.pk)
        self.assertEqual(response.context["world_pages"], [self.page])  # not the hidden one
        self.assertContains(response, reverse("world_page", args=[self.campaign.pk, self.page.slug]))
        response = self.get(self.master, "sheet", self.hero.pk)
        self.assertEqual(set(response.context["world_pages"]), {self.page, self.secret})

    def test_the_master_links_sheets_from_the_page_form(self):
        self.samurai.make_copy(campaigns=[self.campaign])
        url = reverse("world_edit", args=[self.campaign.pk, self.secret.slug])
        response = self.get(self.master, "world_edit", self.secret.slug)
        # The party and the NPC templates; not the copies made for a fight.
        self.assertEqual(set(response.context["form"].fields["sheets"].queryset), {self.hero, self.samurai})
        self.client.post(url, {"title": self.secret.title, "category": "faccion", "sheets": [self.samurai.pk]})
        self.assertEqual(set(self.secret.sheets.all()), {self.samurai})

    def test_wiki_links_open_npc_sheets_only_for_masters(self):
        from .wiki import WikiResolver
        text = "Les cortó el paso un [[Samurái Takeda]]."
        self.assertIn(reverse("sheet", args=[self.campaign.pk, self.samurai.pk]),
                      WikiResolver(self.campaign, self.master, True).inline(text))
        self.assertNotIn("href", WikiResolver(self.campaign, self.player, False).inline(text))

    def test_an_npc_runs_at_its_own_speed(self):
        self.assertEqual(self.samurai.speed, 10)  # its race's
        self.samurai.own_speed = 12
        self.assertEqual(self.samurai.speed, 12)


@almacen_temporal(MEDIA_ROOT=tempfile.mkdtemp(prefix="kiroku-test-media-"))
class LoadSokokuTests(TestCase):
    """«cargar_sokoku»: the 83 NPCs of the bestiary, Balatro (the party's wolf) and the sheets of Zarek, Leah, Thalion,
    Balasar, Ironfist, Pol and Rengar, with their numbers and their pages of the world. A second run keeps them;
    --actualizar rewrites them and --completar adds only what is new."""
    fixtures = ["datos_iniciales_srd", "armas_caseras", "clases_aegis"]

    @classmethod
    def setUpTestData(cls):
        cls.campaign = Campaign.objects.create(name="Infinity Blade", start_date=datetime.date(2026, 1, 1))
        for title, category in (("Shogunato Takeda", "faccion"), ("Thane", "pnj"), ("Eldran", "lugar")):
            Page.objects.create(campaign=cls.campaign, title=title, category=category)

    def load(self, *args):
        out = io.StringIO()
        call_command("cargar_sokoku", *args, stdout=out)
        return out.getvalue()

    def sheet(self, name, npc=True):
        return Character.objects.get(campaigns=self.campaign, name=name, is_npc=npc, template__isnull=True)

    def test_the_bestiary_and_the_party(self):
        out = self.load()
        self.assertIn("84 PNJ y 8 personajes", out)
        self.assertIn("Páginas del mundo que no existen", out)  # this campaign has only three
        self.assertEqual(Character.objects.filter(campaigns=self.campaign, is_npc=True).count(), 84)
        samurai = self.sheet("Samurái Takeda")
        self.assertEqual((samurai.level, samurai.hp, samurai.ac, samurai.speed, samurai.max_ap), (5, 45, 13, 10, 5))
        katana = Weapon.objects.get(item__inventory__character=samurai, item__name="Katana a dos manos")
        # With numbers of its own, it is a copy of a variant of the house Katana (game rule 26), with the Katana's step.
        variant = katana.item.template
        self.assertEqual((variant.name, variant.bespoke, variant.campaign, variant.weapon.to_hit, variant.weapon.damage_per_upgrade),
                         ("Katana a dos manos", True, self.campaign, katana.to_hit, 3))
        self.assertEqual(katana.to_hit_bonus(samurai), 5)
        self.assertEqual(katana.attacks.get().damage_text(samurai), "2d10 + 8")
        self.assertEqual({(e.effect.name, e.value) for e in katana.item.itemeffect_set.select_related("effect")},
                         {("IAIDO", None), ("SANGRADO", 3), ("ESGRIMA", None)})
        self.assertTrue(CharacterAbility.objects.filter(character=samurai, ability__name="Iaido", max_uses=1).exists())
        self.assertEqual(list(samurai.world_pages.values_list("title", flat=True)), ["Shogunato Takeda"])
        self.assertIn("Thane", self.sheet("Thane, señor de la Casa Ix").world_pages.values_list("title", flat=True))

        thalion = self.sheet("Thalion", npc=False)
        self.assertEqual((thalion.char_class.name, thalion.subclass.name, thalion.temp_hp, thalion.hp),
                         ("Paladín", "Juramento de entrega", 107, 110))
        self.assertEqual((thalion.temp_ap, thalion.max_ap, thalion.max_magic_ap, thalion.magic_points), (7, 11, 5, 16))
        self.assertEqual(thalion.spells.count(), 23)
        # Its portrait, from data/sokoku_retratos, uploaded to the image store as it is.
        portrait = Objeto.objects.get(pk=id_de_url(thalion.portrait))
        self.assertEqual(portrait.nombre_original, "thalion.jpg")
        self.assertEqual(portrait.ruta_absoluta.read_bytes(),
                         (Path(__file__).parent / "data" / "sokoku_retratos" / "thalion.jpg").read_bytes())
        # The party's eight (Hayate's too) and Balatro's; the NPC's picture in media/ is not here. The rest: the house weapons' photos
        # (fotos_armas).
        photos = {f"{stem}.jpg" for stem in weapon_photos.PHOTOS.values()}
        self.assertEqual(Objeto.objects.exclude(nombre_original__in=photos).count(), 9)
        self.assertEqual(Item.objects.get(name="Katana", template__isnull=True).image,
                         Objeto.objects.get(nombre_original="katana.jpg").url)
        uploaded = Objeto.objects.count()
        self.load()
        self.assertEqual(Objeto.objects.count(), uploaded)  # a second run uploads nothing again
        zarek = self.sheet("Zarek", npc=False)
        self.assertEqual((zarek.char_class.name, zarek.subclass.name, zarek.subrace.name),
                         ("Artífice", "Artillero", "Legado infernal: infernal"))
        self.assertEqual(zarek.unique_skill.status, UniqueSkill.Status.APROBADA)
        leah = self.sheet("Leah", npc=False)
        self.assertEqual(leah.magic_points_max, 28)  # the Arcane Warrior's «a»: 10 + 2 × level
        # Pol: a half-elf (a species of the house, added to the catalog), with his dragon AP over his cloak's, the magic
        # points he has left and his house spell.
        pol = self.sheet("Pol", npc=False)
        self.assertEqual((pol.race.name, pol.subclass.name, pol.hp, pol.temp_hp, pol.max_ap, pol.temp_ap),
                         ("Semielfo", "Hechicería dracónica", 50, 33, 8, 8))
        self.assertEqual((pol.magic_points, pol.magic_points_max), (34, 36))
        self.assertIn("Crear espíritu", pol.spells.values_list("name", flat=True))
        self.assertEqual(list(pol.race.abilities.values_list("name", flat=True)),
                         ["Visión en la oscuridad (18 m)", "Ancestro feérico"])
        # Rengar: no armor, his pact magic full (2 slots of level 5), the house crossbow with his upgrades at the smith
        # (game rule 26: +1 to hit, +3 damage), his two feats and his portrait framed on his face.
        rengar = self.sheet("Rengar", npc=False)
        self.assertEqual((rengar.char_class.name, rengar.subclass.name, rengar.hp, rengar.ac, rengar.max_ap, rengar.temp_ap),
                         ("Brujo", "Patrón infernal", 45, 13, 0, 0))
        self.assertEqual((rengar.magic_points, rengar.magic_points_max), (10, 10))
        crossbow = Weapon.objects.get(item__inventory__character=rengar, item__name="Ballesta")
        self.assertEqual((crossbow.item.template.name, crossbow.handling_upgrades, crossbow.damage_upgrades), ("Ballesta", 1, 1))
        self.assertEqual((crossbow.to_hit_bonus(rengar), crossbow.damage_text(crossbow.attacks.get(), rengar)), (2, "2d8 + 23"))
        uses = dict(CharacterAbility.objects.filter(character=rengar, max_uses__isnull=False)
                    .values_list("ability__name", "max_uses"))
        self.assertEqual(uses, {"Adepto metamágico": 2, "La suerte del oscuro": 1})
        self.assertTrue(rengar.portrait.endswith("#encuadre=61,20,1.8"))
        # Hayate died in session 53: his sheet comes in dead, at 0 hit points, with his two katanas (Niten) and his
        # unique skill.
        hayate = self.sheet("Hayate", npc=False)
        self.assertEqual((hayate.dead, hayate.temp_hp, hayate.hp, hayate.ac, hayate.level), (True, 0, 41, 18, 9))
        self.assertEqual(set(Weapon.objects.filter(item__inventory__character=hayate, equipped=True)
                             .values_list("item__name", flat=True)),
                         {"Katana", "Katana de fuego", "Escopeta", "Anillo de Llama Rota"})
        self.assertEqual(UniqueSkill.objects.get(character=hayate).name, "Adaptable")
        bow = Weapon.objects.get(item__inventory__character=leah, item__name="Arco largo")
        self.assertEqual(bow.to_hit_bonus(leah), 8)
        balasar = self.sheet("Balasar", npc=False)
        self.assertEqual((balasar.subclass.name, balasar.subrace.name, balasar.speed, balasar.magic_points),
                         ("Círculo de la Luna", "Linaje élfico: elfo de los bosques", 12, 41))
        self.assertTrue(balasar.spells.filter(name="Curación dañina").exists())  # his house spell
        self.assertTrue(CharacterAbility.objects.filter(character=balasar, ability__name="Forma salvaje", max_uses=2).exists())
        # Ironfist, from his «extra» file: a guerrero maestro de combate (added to the catalog), with the house greatsword
        # improved (+3 to hit and +2 to damage on the house numbers) and the house longbow as it is.
        ironfist = self.sheet("Ironfist", npc=False)
        self.assertEqual((ironfist.char_class.name, ironfist.subclass.name, ironfist.level, ironfist.hp, ironfist.ac),
                         ("Guerrero", "Maestro de combate", 9, 75, 16))
        self.assertEqual((ironfist.temp_ap, ironfist.max_ap, ironfist.inspiration, ironfist.player), (8, 9, 2, None))
        greatsword = Weapon.objects.get(item__inventory__character=ironfist, item__name="Espadón")
        self.assertEqual((greatsword.item.template.name, greatsword.to_hit), ("Espadón · Ironfist", "3 + str"))
        self.assertEqual((greatsword.handling_upgrades, greatsword.damage_upgrades, greatsword.damage_per_upgrade), (0, 0, 4))
        self.assertEqual(sorted(greatsword.attacks.values_list("extra", flat=True)), [8, 12, 14])
        self.assertEqual({(e.effect.name, e.value) for e in greatsword.item.itemeffect_set.select_related("effect")},
                         {("BARRIDO", None), ("EMPUJE", 1)})
        bow = Weapon.objects.get(item__inventory__character=ironfist, item__name="Arco Largo")
        self.assertEqual((bow.to_hit, bow.attacks.get().name), ("-3 + dex x2", "Arco Largo · disparo"))
        uses = dict(CharacterAbility.objects.filter(character=ironfist, max_uses__isnull=False)
                    .values_list("ability__name", "max_uses"))
        self.assertEqual(uses, {"Tomar aliento": 1, "Acción súbita": 1, "Indómito": 1, "Superioridad en combate": 5})
        self.assertEqual((ironfist.unique_skill.name, ironfist.unique_skill.status), ("Alumno prodigioso", UniqueSkill.Status.APROBADA))
        self.assertEqual(Inventory.objects.get(character=ironfist, item__name="Poción de curación").quantity, 8)
        self.assertEqual(Objeto.objects.get(pk=id_de_url(ironfist.portrait)).nombre_original, "ironfist.jpg")
        # The bestiary's NPCs with a name of their own are persons; the rest, generic (game rule 25).
        self.assertEqual((self.sheet("Ausar el Vil").unique_person, self.sheet("Bandido").unique_person), (True, False))

    def test_a_second_run_keeps_the_sheets_and_actualizar_rewrites_them(self):
        self.load()
        samurai = self.sheet("Samurái Takeda")
        carried = samurai.inventory_set.count()
        Character.objects.filter(pk=samurai.pk).update(temp_hp=3)
        self.assertIn("92 ya estaban", self.load())
        self.assertEqual(Character.objects.filter(campaigns=self.campaign).count(), 92)
        self.assertEqual(self.sheet("Samurái Takeda").temp_hp, 3)
        self.load("--actualizar")
        samurai = self.sheet("Samurái Takeda")
        self.assertEqual((samurai.temp_hp, samurai.inventory_set.count()), (45, carried))
        self.assertEqual(Character.objects.filter(campaigns=self.campaign).count(), 92)
        self.assertEqual(UniqueSkill.objects.filter(character__name="Zarek").count(), 1)
        self.assertEqual(UniqueSkill.objects.filter(character__name="Ausar el Vil").count(), 1)

    def test_balatro_is_the_partys_wolf_and_the_master_plays_him(self):
        self.load()
        balatro = self.sheet("Balatro")
        self.assertEqual((balatro.race.name, balatro.char_class.name, balatro.level, balatro.hp, balatro.temp_hp,
                          balatro.ac, balatro.speed, balatro.max_ap, balatro.temp_ap),
                         ("Bestia", "Compañero", 7, 60, 60, 15, 15, 2, 2))
        # An NPC of the party for good (game rule 23), a friend and a person of its own, with no player: the master's.
        self.assertEqual((balatro.in_party, balatro.friendly, balatro.unique_person, balatro.player),
                         (Character.InParty.DEFINITIVO, True, True, None))
        self.assertIn(balatro, self.campaign.party)
        bite = Weapon.objects.get(item__inventory__character=balatro, item__name="Mordisco")
        self.assertEqual((bite.to_hit_bonus(balatro), bite.attacks.get().damage_text(balatro)), (8, "2d6 + 8"))
        held = set(balatro.abilities.values_list("name", flat=True))
        self.assertTrue({"Aptitudes caninas", "Compañero de manada", "Mordida de presa", "A la garganta",
                         "Nadie se queda atrás", "Aullido de la manada"} <= held)
        uses = dict(CharacterAbility.objects.filter(character=balatro, max_uses__isnull=False)
                    .values_list("ability__name", "max_uses"))
        self.assertEqual(uses, {"Aullido de la manada": 1, "Comodín": 1})
        self.assertEqual((balatro.unique_skill.name, balatro.unique_skill.status), ("Comodín", UniqueSkill.Status.APROBADA))
        # His portrait, from data/sokoku_retratos like the party's, framed on his face.
        self.assertEqual(Objeto.objects.get(pk=id_de_url(balatro.portrait)).nombre_original, "balatro.jpg")
        self.assertTrue(balatro.portrait.endswith("#encuadre=47,28,1.4"))
        self.assertEqual(list(balatro.world_pages.values_list("title", flat=True)), [])  # «Copito» is not in this campaign

    def test_each_boss_breaks_a_rule_with_its_unique_skill(self):
        self.load()
        skills = dict(UniqueSkill.objects.filter(character__campaigns=self.campaign, character__is_npc=True,
                                                 status=UniqueSkill.Status.APROBADA).values_list("character__name", "name"))
        self.assertEqual(len(skills), 26)  # 25 bosses with a name and Balatro
        self.assertEqual((skills["Ausar el Vil"], skills["Leviatán de Tierra"], skills["Thane, señor de la Casa Ix"]),
                         ("Uno por activación", "El ruido lo llama", "Armadura que se rehace"))
        self.assertNotIn("Bandido", skills)
        galath = self.sheet("Galath, el Desvelador de Secretos")
        self.assertTrue(galath.unique_skill.description.startswith("Rompe una regla: tus decisiones son secretas."))
        self.assertIn("· Contra:", galath.unique_skill.description)
        self.assertFalse(galath.abilities.filter(name="Predicción").exists())  # it is part of «Ya lo sabía» now
        # One that was a plain ability is now the unique skill, held once, with its uses.
        shingen = self.sheet("Takeda Shingen, el Tigre de Kai")
        self.assertEqual(list(shingen.abilities.filter(name="Fūrinkazan, el estandarte").values_list("unique", flat=True)),
                         [True])
        together = CharacterAbility.objects.get(character=self.sheet("Shayne"), ability__name="Juntos")
        self.assertEqual((together.ability.unique, together.max_uses, together.recharge), (True, 1, "corto"))

    def test_completar_adds_only_what_is_new(self):
        self.load()
        # As they were loaded before the bosses had unique skills: Galath with «Predicción», Shingen with his
        # Fūrinkazan as a plain ability; and what the master changed since.
        galath, shingen = self.sheet("Galath, el Desvelador de Secretos"), self.sheet("Takeda Shingen, el Tigre de Kai")
        for one in (galath, shingen):
            one.unique_skill.ability.delete()  # the skill and its row go with it
        prediction = Ability.objects.create(name="Predicción", description="Su primer ataque tiene desventaja.")
        CharacterAbility.objects.create(character=galath, ability=prediction)
        CharacterAbility.objects.create(character=shingen, ability=Ability.objects.create(
            name="Fūrinkazan, el estandarte", description="El texto de antes."))
        CharacterAbility.objects.filter(character=galath, ability__name="Pulso de datos").delete()
        Character.objects.filter(pk=galath.pk).update(temp_hp=7, portrait="https://example.com/galath.jpg")
        out = self.load("--completar")
        self.assertIn("92 ya estaban: solo se les añade lo nuevo de los datos.", out)
        self.assertIn("Galath, el Desvelador de Secretos (Pulso de datos, única: Ya lo sabía)", out)
        self.assertIn("Takeda Shingen, el Tigre de Kai (única: Fūrinkazan, el estandarte)", out)
        galath = self.sheet("Galath, el Desvelador de Secretos")
        self.assertEqual((galath.temp_hp, galath.portrait), (7, "https://example.com/galath.jpg"))
        self.assertEqual(galath.unique_skill.name, "Ya lo sabía")
        self.assertFalse(Ability.objects.filter(pk=prediction.pk).exists())
        self.assertEqual(list(shingen.abilities.filter(name="Fūrinkazan, el estandarte").values_list("unique", flat=True)),
                         [True])
        self.assertNotIn("Completados", self.load("--completar"))  # nothing new the second time

    def test_shayne_and_aurox_act_as_one(self):
        self.load()
        shayne, aurox = self.sheet("Shayne"), self.sheet("Aurox")
        self.assertEqual((shayne.acts_with, aurox.acts_with), (aurox, shayne))
        self.assertEqual((aurox.race.name, aurox.char_class.name, aurox.hp, aurox.ac, aurox.max_ap), ("Constructo", "Jefe", 360, 13, 8))
        self.assertEqual((shayne.level, shayne.hp, shayne.ac, shayne.speed), (12, 90, 17, 12))
        both = {"Cómo pelean juntos"}
        for one in (shayne, aurox):
            self.assertTrue(both <= set(one.abilities.values_list("name", flat=True)))
            self.assertIn("Lo que se cuenta", one.background)
        # Shayne's orders, each with its limit; Aurox's grab is a roll, not a weapon.
        held = {row.ability.name: row for row in shayne.characterability_set.select_related("ability")}
        self.assertTrue({"Órdenes", "¡Ahí!", "¡Trae!", "¡Cúbreme!", "¡Ruge!", "Lánzame", "Juntos"} <= set(held))
        self.assertEqual((held["¡Trae!"].cooldown_rounds, held["Juntos"].max_uses), (2, 1))
        self.assertTrue(aurox.abilities.filter(name="Agarrar").exists())
        self.assertFalse(Weapon.objects.filter(item__inventory__character=aurox, item__name="Agarrar").exists())
        claws = Weapon.objects.get(item__inventory__character=aurox, item__name="Garras")
        self.assertEqual((claws.to_hit_bonus(aurox), claws.attacks.get().damage_text(aurox)), (12, "2d10 + 16"))

    def test_a_sheet_loaded_under_an_older_name_is_renamed_everywhere(self):
        old_name = "Tokiasa Yarikawa (otro nombre)"
        template = Character.objects.create(
            name=old_name, is_npc=True, race=Race.objects.first(), char_class=CharacterClass.objects.first(),
            hp=10, temp_hp=10, ac=10, strength=10, dexterity=10, constitution=10, intelligence=10, wisdom=10, charisma=10)
        template.campaigns.add(self.campaign)
        copy = template.make_copy(campaigns=[self.campaign])
        stale = Ability.objects.create(name="Rasgo viejo", description="Lo que ya no está en el bestiario.")
        CharacterAbility.objects.create(character=template, ability=stale)
        out = self.load()
        self.assertIn("Renombradas y reescritas: Tokiasa Yarikawa.", out)
        # With a copy it cannot hold a unique ability (game rule 11): its unique skill goes as a plain one.
        self.assertIn("Con copias, su habilidad única va como habilidad normal (regla 11): Tokiasa Yarikawa.", out)
        tokiasa = self.sheet("Tokiasa Yarikawa")
        self.assertEqual(list(tokiasa.abilities.filter(name="El campo arde").values_list("unique", flat=True)), [False])
        self.assertEqual(tokiasa.pk, template.pk)
        self.assertEqual(Character.objects.get(pk=copy.pk).name, "Tokiasa Yarikawa 1")
        self.assertEqual((tokiasa.level, tokiasa.hp), (16, 290))
        self.assertFalse(Ability.objects.filter(pk=stale.pk).exists())  # nobody holds it any more
        self.assertFalse(Character.objects.filter(campaigns=self.campaign, name__startswith=old_name).exists())
        self.assertNotIn("Hattori", tokiasa.background)
        self.assertFalse(tokiasa.abilities.filter(name="Nombre verdadero").exists())
        self.assertTrue(tokiasa.abilities.filter(name="Resistencia legendaria").exists())


@almacen_temporal()
class ImagesAsUrlsTests(DemoData):
    """Every image is saved as its URL (ImagenURLField): a file uploaded to the image store by the picker
    (app «almacen»), or a link to an image of another site. The pages show it with <img src>."""

    def upload(self, name="foto.png"):
        response = self.client.post("/almacen/subir/", {"archivo": png_upload(name)})
        self.assertEqual(response.status_code, 201)
        return response.json()["url"]

    def test_the_map_image(self):
        map_ = Map.objects.filter(campaign=self.corona).first()
        self.client.force_login(self.carlos)
        url = self.upload("alforge.png")
        self.client.post(self.url("map_edit", map_.pk), {"name": map_.name, "order": map_.order, "image": url})
        map_.refresh_from_db()
        self.assertEqual(map_.image, url)
        page = self.client.get(self.url("map") + f"?mapa={map_.pk}").content.decode()
        self.assertIn(f'<img src="{url}" referrerpolicy="no-referrer"', page)
        self.assertIn("data-autoenviar", page)  # the toolbar's picker saves the map once the image is uploaded
        self.assertEqual(self.player().get(url).status_code, 200)  # every user of the site sees it

    def test_a_world_page_image(self):
        page = Page.objects.filter(campaign=self.corona, revealed=True).first()
        Page.objects.filter(pk=page.pk).update(image="https://ejemplo.org/faro.jpg")
        shown = self.player().get(self.url("world_page", page.slug)).content.decode()
        self.assertIn('src="https://ejemplo.org/faro.jpg" referrerpolicy="no-referrer"', shown)
        self.client.force_login(self.carlos)
        editor = self.client.get(self.url("world_edit", page.slug)).content.decode()
        self.assertIn("selector-imagen sin-vista", editor)  # the editor's preview shows the picture
        self.assertIn('name="image" value="https://ejemplo.org/faro.jpg"', editor)

    def test_the_campaign_cover(self):
        Campaign.objects.filter(pk=self.corona.pk).update(cover="https://ejemplo.org/corona.jpg")
        self.assertContains(self.player().get(self.url("home")), '<img src="https://ejemplo.org/corona.jpg" referrerpolicy="no-referrer"')

    def test_an_item_picture_and_its_copies(self):
        sword = Item.objects.filter(weapon__isnull=False, template__isnull=True, bespoke=False).first()
        old_copy = sword.make_copy()  # made before the template had a picture
        sword.image = "https://ejemplo.org/espada.png"
        sword.save()
        self.assertEqual((old_copy.image, Item.objects.get(pk=old_copy.pk).shown_image), ("", sword.image))
        self.assertEqual(sword.make_copy().image, sword.image)
        self.client.force_login(self.lucia)
        self.assertContains(self.client.get(reverse("item_list")), f'<span class="miniatura-objeto"><img src="{sword.image}"')
        self.assertContains(self.client.get(reverse("item_detail", args=[sword.pk])),
                            f'<img class="objeto-imagen" src="{sword.image}"')

    def test_no_page_saves_files_any_more(self):
        """The forms with an image send only its URL: no multipart, no file box with a name."""
        self.client.force_login(self.carlos)
        aria = Character.objects.get(name="Aria")
        for url in [self.url("character_edit", aria.pk), self.url("sheet", aria.pk) + "?tab=bio", self.url("diary_board"),
                    self.url("npc_creator") + "?paso=3", self.url("campaign_setup") + "?paso=2"]:
            with self.subTest(url):
                page = self.client.get(url).content.decode()
                self.assertIn("data-selector-imagen", page)
                self.assertNotIn("multipart/form-data", page)
                self.assertIsNone(re.search(r'type="file"[^>]* name=', page))


class CatalogPicturesTests(DemoData):
    """The catalog's items, weapons, armor and spells get an icon of game-icons.net, black on white, kept as its URL
    (catalog_images.py): by name, else by the words in its name, else by its kind. Pictures already chosen stay."""
    FIREBALL = "https://game-icons.net/icons/000000/ffffff/1x1/lorc/fireball.png"

    def test_an_icon_by_name_by_words_or_by_kind(self):
        from .catalog_images import icon_url, item_icon, name_key, spell_icon
        self.assertEqual(name_key("  Ō-yoroi  de General "), "o-yoroi de general")
        self.assertEqual(item_icon("Katana"), "delapouite/katana")
        self.assertEqual(item_icon("ESPADÓN"), "delapouite/two-handed-sword")  # no accents, any case
        self.assertEqual(item_icon("Espada de cristal del norte"), "lorc/broadsword")  # by the words in it
        self.assertEqual([item_icon("Cosa rara", kind) for kind in ("arma", "armadura", None)],
                         ["lorc/crossed-swords", "lorc/scale-mail", "lorc/swap-bag"])  # by its kind
        self.assertEqual(spell_icon("Bola de fuego"), "lorc/fireball")
        self.assertEqual(spell_icon("Lluvia de fuego del abismo"), "lorc/fireball")
        self.assertEqual(spell_icon("Algo nuevo"), "lorc/magic-swirl")
        self.assertEqual(icon_url("lorc/fireball"), self.FIREBALL)

    def test_every_template_and_spell_gets_one_and_chosen_ones_stay(self):
        from .catalog_images import ITEMS_BY_KEY, SPELLS_BY_KEY, name_key
        # Every name of the catalog has an icon of its own (none goes by its words or its kind).
        self.assertFalse([i.name for i in Item.objects.filter(template__isnull=True, bespoke=False)
                          if name_key(i.name) not in ITEMS_BY_KEY])
        self.assertFalse([s.name for s in Spell.objects.all() if name_key(s.name) not in SPELLS_BY_KEY])
        katana = Item.objects.get(name="Katana", template__isnull=True)
        copy = katana.make_copy()
        chosen = Item.objects.filter(template__isnull=True).exclude(pk=katana.pk).first()
        Item.objects.filter(pk=chosen.pk).update(image="https://ejemplo.org/mia.png")
        out = io.StringIO()
        call_command("imagenes_catalogo", stdout=out)
        self.assertFalse(Item.objects.filter(template__isnull=True, image="").exists())
        self.assertFalse(Spell.objects.filter(image="").exists())
        katana.refresh_from_db()
        self.assertEqual(katana.image, "https://game-icons.net/icons/000000/ffffff/1x1/delapouite/katana.png")
        copy = Item.objects.select_related("template").get(pk=copy.pk)
        self.assertEqual((copy.image, copy.shown_image), ("", katana.image))  # a copy shows its template's
        self.assertEqual(Item.objects.get(pk=chosen.pk).image, "https://ejemplo.org/mia.png")
        self.assertEqual(Spell.objects.get(name="Bola de fuego").image, self.FIREBALL)
        call_command("imagenes_catalogo", stdout=out)  # again: nothing new
        self.assertIn("0 objetos y 0 conjuros", out.getvalue().splitlines()[-1])

    def test_spells_show_their_picture(self):
        fireball = Spell.objects.get(name="Bola de fuego")
        Spell.objects.filter(pk=fireball.pk).update(image=self.FIREBALL)
        self.client.force_login(self.lucia)
        self.assertContains(self.client.get(reverse("spell_list")), f'<span class="miniatura-objeto"><img src="{self.FIREBALL}"')
        self.assertContains(self.client.get(reverse("spell_detail", args=[fireball.pk])),
                            f'<img class="objeto-imagen" src="{self.FIREBALL}"')
        aria = Character.objects.get(name="Aria")  # she knows it
        self.assertContains(self.client.get(self.url("sheet", aria.pk) + "?tab=spells"),
                            f'<span class="miniatura-objeto"><img src="{self.FIREBALL}"')
        # The footer credits the icons (CC BY 3.0).
        self.assertContains(self.client.get(reverse("spell_list")), '<a href="https://game-icons.net">game-icons.net</a>')


class CatalogSectionTests(DemoData):
    """«Catálogo», between «Mundo» and «Rumores»: weapons, armor, items, spells, traits and states for everyone in the
    campaign. Players see the general catalog and the party's pieces, never an NPC's own."""

    def catalog(self, client=None, ajax=False, **params):
        query = "&".join(f"{k}={v}" for k, v in params.items())
        response = (client or self.client).get(self.url("catalog") + (f"?{query}" if query else ""),
                                               **(AJAX if ajax else {}))
        self.assertEqual(response.status_code, 200)
        return response.json()["html"] if ajax else response.content.decode()

    def piece(self, name, carrier):
        """A master's own weapon (a copy of the house katana, renamed), carried by `carrier`."""
        katana = Item.objects.get(name="Katana", template__isnull=True)
        own = katana.make_copy()
        Item.objects.filter(pk=own.pk).update(name=name, template=None, bespoke=True)
        Inventory.objects.create(character=carrier, item=own, quantity=1)
        return Item.objects.get(pk=own.pk)

    def test_it_is_in_the_menu_between_the_world_and_the_rumours(self):
        page = self.player().get(self.url("home")).content.decode()
        positions = [page.index(f'href="{self.url(name)}"') for name in ("world", "catalog", "rumours")]
        self.assertEqual(positions, sorted(positions))
        self.assertIn('aria-current="page">Catálogo', self.catalog(self.player()))
        self.client.force_login(User.objects.get(username="nerea"))  # not in the campaign
        self.assertEqual(self.client.get(self.url("catalog")).status_code, 404)

    def test_weapons_with_their_numbers_and_traits(self):
        page = self.catalog(self.player())
        katana = Item.objects.get(name="Katana", template__isnull=True)
        card = page[page.index(f'id="cat-objeto-{katana.pk}"'):]
        card = card[:card.index("</details>")]
        self.assertIn("Golpe 1 + Destreza · 6 ataques", card)
        self.assertIn('<span class="rasgo"', card)  # its traits, explained in the card
        self.assertIn("2d8 + 7", card)  # «slash · 1 mano»: 2d8, extra 7
        self.assertIn("mod. de Fuerza", card)  # the blunt attacks add Strength
        self.assertIn("Penetrante 1", card)
        context = self.player().get(self.url("catalog")).context
        self.assertEqual([t["key"] for t in context["tabs"]], ["armas", "armaduras", "objetos", "conjuros", "rasgos"])
        self.assertTrue(context["tabs"][0]["current"])
        # A part of the catalog by AJAX: the section only.
        html = self.catalog(self.player(), ajax=True, tipo="objetos")
        self.assertTrue(html.lstrip().startswith('<div id="catalogo"'))
        self.assertIn("Poción de curación", html)

    def test_players_never_see_the_pieces_of_the_npcs(self):
        orc = Combatant.objects.filter(encounter__campaign=self.corona, character__is_npc=True).first().character
        claw = self.piece("Garra del jefe orco", orc)
        heirloom = self.piece("Hoja de la familia de Aria", Character.objects.get(name="Aria"))
        page = self.catalog(self.player())
        self.assertNotIn(claw.name, page)
        self.assertIn(heirloom.name, page)
        card = page[page.index(f'id="cat-objeto-{heirloom.pk}"'):]
        self.assertIn("Del grupo", card[:card.index("</summary>")])
        self.assertIn("Lo lleva el grupo", card[:card.index("</details>")])
        # The master sees what players see, and the NPCs' pieces when asking for them, marked as theirs alone.
        self.client.force_login(self.carlos)
        self.assertNotIn(claw.name, self.catalog())
        page = self.catalog(pnj=1)
        card = page[page.index(f'id="cat-objeto-{claw.pk}"'):]
        self.assertIn("Solo máster", card[:card.index("</summary>")])
        self.assertNotIn(claw.name, self.catalog(self.player(), pnj=1))  # a player asking for them gets nothing more

    def test_spells_by_level_and_class_with_their_text_on_demand(self):
        self.client.force_login(self.lucia)
        context = self.client.get(self.url("catalog") + "?tipo=conjuros&nivel=3").context
        self.assertTrue(context["cards"])
        self.assertEqual({Spell.objects.get(pk=int(c["id"].split("-")[1])).level for c in context["cards"]}, {3})
        wizard = CharacterClass.objects.get(name="Mago")
        context = self.client.get(self.url("catalog") + f"?tipo=conjuros&clase={wizard.pk}").context
        self.assertEqual(len(context["cards"]), wizard.spells.count())
        fireball = Spell.objects.get(name="Bola de fuego")
        card = next(c for c in context["cards"] if c["id"] == f"conjuro-{fireball.pk}")
        self.assertEqual((card["badge"], card["line"]), ("8d6", "Nivel 3 · Acción · 50 m"))
        # Its text comes when the card opens; without JavaScript, the spell's page.
        body = self.url("catalog_spell", fireball.pk)
        html = self.client.get(body, **AJAX).json()["html"]
        self.assertIn(fireball.description[:40], html)
        self.assertIn("1d6 por nivel extra", html)
        self.assertIn("Lo conocen en el grupo:</b> Aria", html)  # she knows it
        self.assertRedirects(self.client.get(body), reverse("spell_detail", args=[fireball.pk]),
                             fetch_redirect_response=False)

    def test_traits_and_states_and_the_search(self):
        page = self.catalog(self.player(), tipo="rasgos")
        self.assertIn("SANGRADO", page)
        self.assertIn("Lo tienen:", page)  # the weapons with the trait
        self.assertIn("Quemado", page)
        self.assertIn('class="ficha-catalogo-icono estado-icono tono-quemado"', page)
        # The search without JavaScript: by name, without accents or capitals.
        context = self.player().get(self.url("catalog") + "?tipo=objetos&q=POCION").context
        self.assertEqual([c["name"] for c in context["cards"]], ["Poción de curación"])
        self.assertIn('q=POCION', self.catalog(self.player(), tipo="objetos", q="POCION"))  # the tabs keep it


class CharacterSearchTests(DemoData):
    """«Personajes» has a search box: it filters the party, the campaign's NPCs and the templates as you type (every word,
    by name, race, class, subclass, player or template, without accents or capitals); without JavaScript, by ?q=."""

    def names(self, response, key):
        return [getattr(x, "name", None) or x["character"].name for x in response.context[key]]

    def test_every_card_and_row_carries_what_the_search_looks_in(self):
        self.client.force_login(self.carlos)
        page = self.client.get(self.url("characters")).content.decode()
        self.assertIn('data-filtrar="#personajes"', page)
        aria = Character.objects.get(name="Aria")
        from .catalog_images import name_key
        self.assertIn(f'data-buscar="{name_key(" ".join([aria.name, aria.race.name]))}', page)
        self.assertEqual(page.count("data-filtro-grupo"), 3)  # the party, the campaign's NPCs and the templates
        orc = Character.objects.filter(campaigns=self.corona, is_npc=True, template__isnull=False).first()
        self.assertIn(name_key(orc.template.name), page[page.index(f'<b>{orc.name}</b>') - 300:])  # a copy, by its template too
        self.assertIn('data-filtrar="#personajes"', self.player().get(self.url("characters")).content.decode())

    def test_without_javascript_the_server_filters(self):
        self.client.force_login(self.carlos)
        response = self.client.get(self.url("characters") + "?q=ARIA")
        self.assertEqual(self.names(response, "party"), ["Aria"])
        self.assertEqual(self.names(response, "npcs"), [])
        self.assertContains(response, "Ningún PNJ de la campaña con ese nombre.")
        orcs = self.client.get(self.url("characters") + "?q=orco saqueador")  # every word, in any order
        self.assertEqual(self.names(orcs, "party"), [])
        self.assertTrue(self.names(orcs, "npcs"))
        self.assertTrue(all("orco" in name.lower() for name in self.names(orcs, "npcs")))
        self.assertContains(orcs, "Nadie del grupo con ese nombre.")
        # The XP for the party is given whatever the search shows.
        self.assertEqual(len(orcs.context["xp_party"]), len(self.client.get(self.url("characters")).context["party"]))


class PartyNpcsHiddenAndPersonsTests(DemoData):
    """Game rules 23 to 25: an NPC in the party, for a while or for good; a character hidden from the players; and NPCs
    who are persons (they die, they keep their wounds) or generic (they never die, every fight finds them whole)."""

    def setUp(self):
        self.oswin = Character.objects.get(name="Oswin, el mercader")  # a person of the demo
        self.orc = Character.objects.get(name="Saqueador orco 1")  # a generic copy
        self.client.force_login(self.carlos)

    def settings(self, character, client=None, **data):
        return (client or self.client).post(self.url("character_settings", character.pk), data)

    def fight(self, action, **data):
        return self.client.post(self.url("turns_action"), {"accion": action, **data}, **AJAX).json()

    def test_an_npc_joins_the_party_for_a_while_or_for_good(self):
        self.settings(self.oswin, grupo="temporal")
        self.oswin.refresh_from_db()
        self.assertEqual(self.oswin.in_party, Character.InParty.TEMPORAL)
        self.assertIn(self.oswin, self.corona.party)
        self.assertFalse(next(c for c in self.client.get(self.url("characters")).context["xp_party"]
                              if c == self.oswin).xp_ticked)  # for a while: no XP unless the master ticks it
        Character.objects.filter(pk=self.oswin.pk).update(notes="Miente sobre de dónde salió la corona.")
        # Players see him in «El grupo» and open his sheet, but never the master's notes.
        page = self.player().get(self.url("characters")).content.decode()
        self.assertIn(f'id="personaje-{self.oswin.pk}"', page)
        self.assertIn("PNJ · temporal", page)
        self.client.post(self.url("sheet_view", self.oswin.pk), {"vista": "ficha"})
        sheet = self.client.get(self.url("sheet", self.oswin.pk))
        self.assertEqual(sheet.status_code, 200)
        self.assertNotContains(sheet, "Miente sobre")
        self.assertIn(self.oswin, visible_characters(self.lucia))
        self.assertEqual(self.settings(self.oswin, self.client, grupo="").status_code, 403)  # only the master
        # A fight starts with him, on the party's side, with his numbers for the players.
        self.client.force_login(self.carlos)
        self.fight("terminar")
        self.fight("empezar")
        fighter = Combatant.objects.get(encounter__campaign=self.corona, encounter__active=True, character=self.oswin)
        self.assertTrue(fighter.with_party)
        self.assertIn(f'data-valor="vida-{fighter.pk}"', self.player().get(self.url("turns"), **AJAX).json()["html"])
        # For good, then out of the party: his sheet is the master's again.
        self.client.force_login(self.carlos)
        self.settings(self.oswin, grupo="definitivo")
        self.assertTrue(next(c for c in self.client.get(self.url("characters")).context["xp_party"] if c == self.oswin).xp_ticked)
        self.settings(self.oswin, grupo="")
        self.assertNotIn(self.oswin, self.corona.party)
        self.assertEqual(self.player().get(self.url("sheet", self.oswin.pk)).status_code, 404)

    def test_a_hidden_character_is_out_of_the_players_lists(self):
        brom = Character.objects.get(name="Brom")
        self.assertIn("queda oculto", self.client.post(self.url("character_settings", brom.pk), {"oculto": "1"}, **AJAX).json()["msg"])
        sheet = f'href="{self.url("sheet", brom.pk)}"'
        for url in (self.url("characters"), self.url("home"), self.url("world") + "?cat=pj"):
            with self.subTest(url):
                self.assertNotContains(self.player().get(url), sheet)
        self.assertEqual(self.client.get(self.url("sheet", brom.pk)).status_code, 404)
        self.assertNotIn(brom, visible_characters(self.lucia))
        # His own player still sees him, and so does the master, marked.
        iker = self.client_class()
        iker.force_login(User.objects.get(username="iker"))
        self.assertContains(iker.get(self.url("characters")), f'id="personaje-{brom.pk}"')
        self.assertEqual(iker.get(self.url("sheet", brom.pk)).status_code, 200)
        self.client.force_login(self.carlos)
        self.assertContains(self.client.get(self.url("characters")), "oculto-jugadores")
        # A new fight starts without him: it would give him away.
        self.fight("terminar")
        self.fight("empezar")
        fight = Encounter.objects.get(campaign=self.corona, active=True)
        self.assertNotIn(brom.pk, set(fight.combatants.values_list("character_id", flat=True)))
        self.settings(brom, oculto="0")
        self.assertIn(brom, visible_characters(self.lucia))

    def test_a_generic_npc_never_dies_and_every_fight_finds_it_whole(self):
        orc = Combatant.objects.get(encounter__campaign=self.corona, encounter__active=True, character=self.orc)
        self.assertIn("queda fuera de combate", self.fight("dano", cantidad=99, combatiente=orc.pk)["msg"])
        self.orc.refresh_from_db()
        self.assertEqual((self.orc.temp_hp, self.orc.dead, self.orc.out_of_combat), (0, False, True))
        html = self.client.get(self.url("turns"), **AJAX).json()["html"]
        card = html[html.index(f'id="combatiente-{orc.pk}"'):]
        self.assertIn("Fuera de combate", card[:card.index("</summary>")])
        # A person dies as ever: Lady Morwen.
        morwen = Character.objects.get(name="Lady Morwen")
        self.fight("anadir", personaje=morwen.pk)
        fighter = Combatant.objects.get(encounter__campaign=self.corona, encounter__active=True, character=morwen)
        self.fight("dano", cantidad=999, combatiente=fighter.pk)
        morwen.refresh_from_db()
        self.assertTrue(morwen.dead)
        refused = self.client.post(self.url("character_settings", morwen.pk), {"unico": "0"}, **AJAX).json()
        self.assertIn("está muerto", refused["msg"])  # a dead one stays a person
        # The orc, burning and with a use spent, comes into the next fight whole.
        add_condition(Effect.objects.get(name="Quemado"), 3, character=self.orc)
        ability = CharacterAbility.objects.create(character=self.orc, ability=Ability.objects.first(), max_uses=2,
                                                  uses_left=0, cooldown_rounds=3, cooldown_left=2)
        self.fight("terminar")
        self.fight("empezar")
        self.fight("anadir", personaje=self.orc.pk)
        self.orc.refresh_from_db()
        ability.refresh_from_db()
        self.assertEqual((self.orc.temp_hp, self.orc.temp_ap), (self.orc.hp, self.orc.max_ap))
        self.assertEqual((ability.uses_left, ability.cooldown_left), (2, 0))
        self.assertFalse(self.orc.activeeffect_set.exists())
        # A copy of a hurt generic template comes in whole too.
        template = Character.objects.get(name="Saqueador orco")
        Character.objects.filter(pk=template.pk).update(temp_hp=1)
        self.fight("anadir", plantilla=template.pk)
        copy = Character.objects.filter(template=template).order_by("-pk").first()
        self.assertEqual(copy.temp_hp, copy.hp)
        # A person is never copied: it comes in itself, once, and «into the campaign» makes no copy either.
        before = Character.objects.count()
        self.fight("anadir", plantilla=self.oswin.pk)
        self.assertEqual(Character.objects.count(), before)
        self.assertTrue(Combatant.objects.filter(encounter__active=True, encounter__campaign=self.corona, character=self.oswin).exists())
        self.assertIn("ya está en el combate", self.fight("anadir", plantilla=self.oswin.pk)["msg"])
        self.client.post(self.url("character_copy", self.oswin.pk))
        self.assertEqual(Character.objects.count(), before)
        with self.assertRaises(ValueError):
            self.oswin.make_copy()

    def test_the_npcs_already_dead_were_persons(self):
        migration = importlib.import_module("CampaignManager.migrations.0040_party_npcs_hidden_and_persons")
        Character.objects.filter(pk=self.orc.pk).update(dead=True)
        migration.the_dead_were_persons(django_apps, None)
        self.orc.refresh_from_db()
        self.assertTrue(self.orc.unique_person)
        self.assertFalse(Character.objects.get(name="Saqueador orco 2").unique_person)


class CampaignDeleteTests(DemoData):
    """A master deletes their own campaign: the page says first what goes and what stays, and the
    campaign's name is written to confirm. Its NPCs and the sheets without a player go with it;
    the players' characters stay theirs."""

    def setUp(self):
        self.ecos = Campaign.objects.get(name="Ecos de Kioto")
        self.race, self.char_class = Race.objects.first(), CharacterClass.objects.first()

    def sheet(self, name, *campaigns, **fields):
        values = dict(name=name, race=self.race, char_class=self.char_class, hp=10, temp_hp=10, ac=12, strength=10,
                      dexterity=10, constitution=10, intelligence=10, wisdom=10, charisma=10)
        values.update(fields)
        character = Character.objects.create(**values)
        character.campaigns.set(campaigns)
        return character

    def test_the_page_says_what_goes_and_what_stays(self):
        self.sheet("Zarek", self.corona)  # a sheet without a player, only here
        self.client.force_login(self.carlos)
        page = self.client.get(self.url("campaign_delete")).content.decode()
        self.assertIn("¿Borrar «La Corona de Ceniza»?", page)
        self.assertIn(f"Sesiones del diario: {Session.objects.filter(campaign=self.corona).count()}", page)
        self.assertIn("Personajes no jugadores (plantillas y copias): 4", page)  # Oswin, Morwen and two orcs
        self.assertIn("Las fichas sin jugador que solo están en esta campaña: Zarek", page)
        for name in ("Aria", "Brom", "Kaida"):
            self.assertIn(f'<li class="chip">{name} <span', page)
        self.assertIn('name="nombre"', page)
        # The assistant, at its foot, takes there.
        self.assertContains(self.client.get(self.url("campaign_setup")), self.url("campaign_delete"))

    def test_only_its_masters(self):
        for user, status in [(self.lucia, 403), (User.objects.get(username="iker"), 403),
                             (User.objects.create_user("ajena", password="x"), 404)]:
            self.client.force_login(user)
            self.assertEqual(self.client.get(self.url("campaign_delete")).status_code, status)
            self.assertEqual(self.client.post(self.url("campaign_delete"), {"nombre": self.corona.name}).status_code, status)
        self.assertTrue(Campaign.objects.filter(pk=self.corona.pk).exists())

    def test_a_wrong_name_deletes_nothing(self):
        self.client.force_login(self.carlos)
        response = self.client.post(self.url("campaign_delete"), {"nombre": "La Corona"})
        self.assertContains(response, "El nombre no coincide")
        self.assertTrue(Campaign.objects.filter(pk=self.corona.pk).exists())

    def test_deleting_it(self):
        from . import bespoke
        pk, other_campaigns = self.corona.pk, Campaign.objects.exclude(pk=self.corona.pk)
        content = ["sessions", "events", "pages", "quests", "board_cards", "scenes", "maps", "rumours", "encounters"]
        before = {(c.pk, name): getattr(c, name).count() for c in other_campaigns for name in content}
        loose = self.sheet("Zarek", self.corona)                       # no player, only here: goes
        shared = self.sheet("Mercenario", self.corona, self.ecos, is_npc=True)  # also in Ecos: stays
        lent = self.sheet("Ronin", self.corona, is_npc=True)           # only here, but a copy fights in Ecos
        lent_copy = lent.make_copy(campaigns=[self.ecos])
        oswin = Character.objects.get(name="Oswin, el mercader")
        sword = bespoke.give(oswin, Item.objects.filter(weapon__isnull=False, template__isnull=True).first())
        aria_items = set(Item.objects.filter(inventory__character__name="Aria").values_list("pk", flat=True))

        self.client.force_login(self.carlos)
        response = self.client.post(self.url("campaign_delete"), {"nombre": "  la corona de ceniza "}, follow=True)
        self.assertContains(response, "Campaña «La Corona de Ceniza» borrada.")
        self.assertFalse(Campaign.objects.filter(pk=pk).exists())
        for model in (Session, TimelineEvent, Page, Quest, BoardCard, Map, Encounter, Rumour):
            self.assertFalse(model.objects.filter(campaign_id=pk).exists(), model.__name__)
        # The players' characters stay, with what they carry.
        for name in ("Aria", "Brom", "Kaida"):
            self.assertTrue(Character.objects.filter(name=name).exists())
        self.assertEqual(set(Item.objects.filter(inventory__character__name="Aria").values_list("pk", flat=True)), aria_items)
        # Its NPCs and the sheet without a player go, with their own weapons; the general template stays.
        gone = ["Oswin, el mercader", "Lady Morwen", "Saqueador orco 1", "Saqueador orco 2", "Zarek"]
        self.assertFalse(Character.objects.filter(name__in=gone).exists())
        self.assertFalse(Item.objects.filter(pk=sword.pk).exists())
        self.assertTrue(Item.objects.filter(pk=sword.template_id).exists())
        self.assertTrue(Character.objects.filter(name="Saqueador orco", campaigns__isnull=True).exists())
        # What another campaign uses stays: the shared NPC, and the template of a copy in Ecos, now Ecos's.
        self.assertEqual(list(Character.objects.get(pk=shared.pk).campaigns.all()), [self.ecos])
        self.assertTrue(Character.objects.filter(pk=lent_copy.pk).exists())
        self.assertEqual(list(Character.objects.get(pk=lent.pk).campaigns.all()), [self.ecos])
        self.assertIn(Character.objects.get(pk=lent.pk), npc_templates_for(self.ecos))
        self.assertFalse(Character.objects.filter(pk=loose.pk).exists())
        # The other campaigns, untouched.
        self.assertEqual({(c.pk, name): getattr(c, name).count() for c in other_campaigns for name in content}, before)

    def test_in_english(self):
        from django.utils import translation
        self.client.force_login(self.carlos)
        with translation.override("es"):  # the request switches to English: back to Spanish after it
            page = self.client.get(f"/en/c/{self.corona.pk}/borrar/").content.decode()
        self.assertIn("Delete «La Corona de Ceniza»?", page)
        self.assertIn("Delete the campaign for good", page)


@almacen_temporal()
class PortraitFramingTests(DemoData):
    """A portrait is framed (which part shows, and the zoom) without touching the file, and the one it
    replaces goes from the image store at once when nothing else uses it."""

    def test_the_old_portrait_goes_and_the_framing_shows_everywhere(self):
        aria = Character.objects.get(name="Aria")
        self.client.force_login(self.lucia)
        old = self.client.post("/almacen/subir/", {"archivo": png_upload("vieja.png")}).json()
        new = self.client.post("/almacen/subir/", {"archivo": png_upload("nueva.png")}).json()
        url = self.url("sheet_action", aria.pk)
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(url, {"accion": "retrato", "retrato": old["url"]})
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(url, {"accion": "retrato", "retrato": new["url"] + "#encuadre=30,15,1.6"})
        # The old one stays among its portraits (its gallery), with its framing; taken away from there, it goes from the
        # image store at once, as nothing else uses it.
        self.assertTrue(Objeto.objects.filter(pk=old["id"]).exists())
        self.assertTrue(Objeto.objects.filter(pk=new["id"]).exists())
        self.assertEqual(sorted(i.url for i in aria.images.all()), sorted([old["url"], new["url"] + "#encuadre=30,15,1.6"]))
        kept = aria.images.get(url=old["url"])
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(url, {"accion": f"galeria_quitar:{kept.pk}"})
        self.assertFalse(Objeto.objects.filter(pk=old["id"]).exists())
        style = 'style="object-position:30% 15%;scale:1.6;transform-origin:30% 15%"'
        self.assertIn(style, self.client.get(self.url("characters")).content.decode())
        sheet = self.client.get(self.url("sheet", aria.pk) + "?tab=bio").content.decode()
        self.assertIn(style, sheet)
        self.assertIn('data-encuadre="personaje"', sheet)
        self.assertIn('data-nombre="Aria"', sheet)

    def test_the_fight_card_shows_the_framing(self):
        aria = Character.objects.get(name="Aria")
        Character.objects.filter(pk=aria.pk).update(portrait="https://ejemplo.org/aria.png#encuadre=60,10,2")
        encounter = Encounter.objects.filter(campaign=self.corona, active=True).first()
        if encounter is None or not encounter.combatants.filter(character=aria).exists():
            self.skipTest("Aria is not in the demo's fight")
        self.client.force_login(self.carlos)
        self.assertContains(self.client.get(self.url("turns")),
                            '<img src="https://ejemplo.org/aria.png#encuadre=60,10,2" referrerpolicy="no-referrer" '
                            'style="object-position:60% 10%;scale:2;transform-origin:60% 10%"')


def form_data(*forms_):
    """What the browser sends for these unbound forms and formsets, as they are filled in."""
    data = {}
    for form in forms_:
        if form is None:
            continue
        subforms = [form]
        if hasattr(form, "management_form"):
            management = form.management_form
            data.update({management.add_prefix(k): v for k, v in management.initial.items()})
            subforms = form.forms
        for one in subforms:
            for name, field in one.fields.items():
                value = one.initial.get(name, field.initial)
                if value is None or value is False:
                    continue
                if isinstance(value, (list, tuple)):
                    value = [getattr(v, "pk", v) for v in value]
                data[one.add_prefix(name)] = getattr(value, "pk", value)
    return data


class GenericInstancesTests(DemoData):
    """Game rule 25: a generic NPC comes into a fight as many times as the master wants, each one only in that fight,
    with its own hit points, AP and states; its sheet is neither copied nor touched."""

    def setUp(self):
        self.client.force_login(self.carlos)
        self.orc = Character.objects.get(name="Saqueador orco")  # a generic template of the general bestiary
        self.encounter = Encounter.objects.get(campaign=self.corona, active=True)

    def fight(self, action, **data):
        return self.client.post(self.url("turns_action"), {"accion": action, **data}, **AJAX).json()

    def test_three_of_a_kind_without_copying_the_sheet(self):
        sheets = Character.objects.count()
        # The demo's fight already has the copies «Saqueador orco 1» and «2» (sheets of their own): the numbers go on.
        taken = {c.display_name for c in self.encounter.combatants.select_related("character")}
        msg = self.fight("anadir", plantilla=self.orc.pk, cuantos=3)["msg"]
        self.assertEqual(Character.objects.count(), sheets)
        fighters = list(Combatant.objects.filter(encounter=self.encounter, character=self.orc))
        names = [f.display_name for f in fighters]
        self.assertEqual(len(set(names)), 3)
        self.assertFalse(set(names) & taken)
        self.assertEqual(msg, f"{names[0]}, {names[1]} y {names[2]} entran en el combate.")
        self.assertTrue(all(f.instance and f.hp == f.hp_max == self.orc.hp and f.ap == self.orc.max_ap for f in fighters))
        self.assertFalse(self.orc.campaigns.exists())  # the general template stays general
        # Each one is hurt on its own, through its AP; the sheet stays whole.
        first, second, third = fighters
        self.fight("dano", combatiente=first.pk, cantidad=first.ap + 4)
        first.refresh_from_db()
        second.refresh_from_db()
        self.orc.refresh_from_db()
        self.assertEqual((first.hp, second.hp, self.orc.temp_hp), (first.hp_max - 4, second.hp_max, self.orc.hp))
        self.assertIn("fuera de combate", self.fight("dano", combatiente=first.pk, cantidad=999)["msg"].lower())
        first.refresh_from_db()
        self.assertEqual(first.hp, 0)
        html = self.client.get(self.url("turns"), **AJAX).json()["html"]
        card = html[html.index(f'id="combatiente-{first.pk}"'):]
        self.assertIn("Fuera de combate", card[:card.index("</summary>")])
        self.assertIn("Solo en este combate", html)
        # Its states are its own too, and they tick with the round.
        burning = Effect.objects.get(name="Quemado")
        self.fight("estado_anadir", combatiente=second.pk, efecto=burning.pk, rondas=1)
        self.assertTrue(second.effects.filter(effect=burning).exists())
        self.assertFalse(ActiveEffect.objects.filter(character=self.orc).exists())
        self.fight("ronda")
        self.assertFalse(second.effects.exists())
        # One more after one taken out: never a name already in the fight.
        self.fight("quitar", combatiente=third.pk)
        self.fight("anadir", plantilla=self.orc.pk)
        fighters_now = [c.display_name for c in self.encounter.combatants.select_related("character")]
        self.assertEqual(len(fighters_now), len(set(fighters_now)))
        # Players see the instances without their numbers.
        html = self.player().get(self.url("turns"), **AJAX).json()["html"]
        self.assertIn(f'id="combatiente-{second.pk}"', html)
        self.assertNotIn(f'data-valor="vida-{second.pk}"', html)

    def test_a_campaign_npc_comes_in_again_and_a_person_once(self):
        copy = Character.objects.get(name="Saqueador orco 1")  # a generic copy, already in the demo's fight
        Character.objects.filter(pk=copy.pk).update(temp_hp=3)  # hurt in this fight, on its own sheet
        self.fight("anadir", personaje=copy.pk, cuantos=2)
        copy.refresh_from_db()
        self.assertEqual(copy.temp_hp, 3)  # more of it come in; the one fighting is not healed
        instances = Combatant.objects.filter(encounter=self.encounter, character=copy, hp_max__isnull=False)
        self.assertEqual(instances.count(), 2)
        self.assertTrue(all(c.name.startswith("Saqueador orco ") and c.name.count(" ") == 2 for c in instances))
        context = self.client.get(self.url("turns")).context
        self.assertIn(copy, list(context["add_npcs"]))  # still offered: one more is always possible
        morwen = Character.objects.get(name="Lady Morwen")
        self.fight("anadir", personaje=morwen.pk, cuantos=3)
        self.assertEqual(Combatant.objects.filter(encounter=self.encounter, character=morwen).count(), 1)
        self.assertFalse(Combatant.objects.get(encounter=self.encounter, character=morwen).instance)
        self.assertNotIn(morwen, list(self.client.get(self.url("turns")).context["add_npcs"]))

    def test_into_the_turns_from_the_characters_page(self):
        response = self.client.post(self.url("character_copy", self.orc.pk), {"turnos": "1"}, **AJAX)
        self.assertIn("entra en el combate", response.json()["msg"])
        self.assertTrue(Combatant.objects.filter(encounter=self.encounter, character=self.orc, hp_max__isnull=False).exists())


class SmithAndGoldTests(DemoData):
    """Game rule 26 by the players: they upgrade their own weapons (up to 5 handling and 5 damage) and armor (+1 AP or
    +1 magic AP each), and the campaign's masters are told each time. Gold is always in the inventory, and the master
    moves it in quick steps."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from .equipment import normalize_weapons
        normalize_weapons()

    def setUp(self):
        self.aria = Character.objects.get(name="Aria")
        self.katana = Item.objects.get(name="Katana", template__isnull=True)
        self.sheet_url = self.url("sheet_action", self.aria.pk)

    def row_of(self, item):
        return Inventory.objects.get(character=self.aria, item=item)

    def post(self, action, **data):
        return self.client.post(self.sheet_url, {"accion": action, **data}, **AJAX).json()

    def test_a_player_upgrades_her_weapon_and_the_master_is_told(self):
        copy = bespoke.give(self.aria, self.katana)
        row = self.row_of(copy)
        self.player()
        answer = self.post("mejora_golpe_mas", valor=row.pk)
        self.assertFalse(answer["error"])
        self.assertIn("El máster ya lo sabe", answer["msg"])
        notice = Notification.objects.get(recipient=self.carlos)
        self.assertIn("ha mejorado la maniobrabilidad de Katana (Aria)", notice.text)
        self.assertIn("?tab=act", notice.url)
        self.assertFalse(Notification.objects.filter(recipient=self.lucia).exists())
        # Up to 5 damage upgrades.
        for _ in range(rules.MAX_DAMAGE_UPGRADES):
            self.assertFalse(self.post("mejora_dano_mas", valor=row.pk)["error"])
        answer = self.post("mejora_dano_mas", valor=row.pk)
        self.assertTrue(answer["error"])
        self.assertIn("el máximo", answer["msg"])
        self.assertEqual(Weapon.objects.get(item=copy).damage_upgrades, 5)
        self.assertEqual(Notification.objects.filter(recipient=self.carlos).count(), 1 + 5)
        self.post("mejora_dano_menos", valor=row.pk)
        self.assertIn("ha quitado una mejora del daño", Notification.objects.filter(recipient=self.carlos).first().text)
        page = self.client.get(self.url("sheet", self.aria.pk) + "?tab=act").content.decode()
        self.assertIn("Daño 4/5 · +", page)
        self.assertIn('title="Mejoras de daño">4/5</span>', page)
        self.assertIn("Cada mejora avisa al máster.", page)
        # The master's own upgrades tell no one.
        self.client.force_login(self.carlos)
        before = Notification.objects.count()
        self.assertNotIn("El máster ya lo sabe", self.post("mejora_golpe_mas", valor=row.pk)["msg"])
        self.assertEqual(Notification.objects.count(), before)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Weapon.objects.filter(item=copy).update(damage_upgrades=6)

    def wear(self):
        template = Armor.objects.filter(item__template__isnull=True, ap__gte=1).select_related("item").first().item
        copy = bespoke.give(self.aria, template)
        Armor.objects.filter(item__inventory__character=self.aria).update(equipped=False)
        Armor.objects.filter(item=copy).update(equipped=True)
        aria = Character.objects.get(pk=self.aria.pk)
        Character.objects.filter(pk=aria.pk).update(temp_ap=aria.max_ap)
        return copy

    def test_armor_upgrades(self):
        copy = self.wear()
        row = self.row_of(copy)
        aria = Character.objects.get(pk=self.aria.pk)
        ap, magic = aria.max_ap, aria.max_magic_ap
        self.player()
        answer = self.post("mejora_ap_mas", valor=row.pk)
        self.assertIn("1 mejora de AP", answer["msg"])
        self.post("mejora_map_mas", valor=row.pk)
        self.post("mejora_map_mas", valor=row.pk)
        aria.refresh_from_db()
        self.assertEqual((aria.max_ap, aria.max_magic_ap), (ap + 1, magic + 2))
        self.assertEqual(aria.temp_ap, ap + 1)  # the new point, at once
        armor = Armor.objects.get(item=copy)
        self.assertEqual((armor.ap_upgrades, armor.magic_ap_upgrades), (1, 2))
        texts = list(Notification.objects.filter(recipient=self.carlos).values_list("text", flat=True))
        self.assertEqual(len(texts), 3)
        self.assertTrue(any("ha mejorado el AP mágico" in t for t in texts))
        self.assertIn("(+1 de mejoras)", self.client.get(self.url("sheet", self.aria.pk)).content.decode())
        page = self.client.get(self.url("sheet", self.aria.pk) + "?tab=inv").content.decode()
        self.assertIn("AP 1 · +1", page)
        self.assertIn("AP mágico 2 · +2", page)
        self.assertIn('title="Mejoras de AP mágico">2</span>', page)
        self.assertIn('value="mejora_map_mas"', page)
        # Taken back: only the upgrades, and the current AP follow.
        self.post("mejora_ap_menos", valor=row.pk)
        self.assertTrue(self.post("mejora_ap_menos", valor=row.pk)["error"])
        aria.refresh_from_db()
        self.assertEqual((aria.max_ap, aria.temp_ap), (ap, ap))
        # A copy of the piece keeps them; a copy of the template starts without.
        copy = Item.objects.get(pk=copy.pk)
        self.assertEqual(copy.make_copy().armor.magic_ap_upgrades, 2)
        self.assertEqual(copy.template.make_copy().armor.magic_ap_upgrades, 0)

    def test_gold_is_always_in_the_inventory(self):
        Inventory.objects.filter(character=self.aria, item__name="Pieza de oro (po)").delete()
        self.player()
        page = self.client.get(self.url("sheet", self.aria.pk) + "?tab=inv").content.decode()
        self.assertIn('id="oro"', page)
        self.assertIn('<span data-valor="oro">0</span> po', page)
        self.assertNotIn("oro_mas:", page)  # the quick steps are the master's
        self.assertEqual(self.client.post(self.sheet_url, {"accion": "oro_mas:100"}, **AJAX).status_code, 403)
        self.client.force_login(self.carlos)
        page = self.client.get(self.url("sheet", self.aria.pk) + "?tab=inv").content.decode()
        self.assertIn('value="oro_mas:100"', page)
        self.assertIn('value="oro_menos:10"', page)
        self.assertIn("Oro de Aria: 0 → 100 po.", self.post("oro_mas:100")["msg"])
        self.post("oro_mas:10")
        self.post("oro_menos:1")
        self.assertEqual(self.row_of(Item.objects.get(name="Pieza de oro (po)", template__isnull=True)).quantity, 109)
        self.assertIn("109 → 9 po", self.post("oro_menos:100")["msg"])
        self.assertIn("9 → 0 po", self.post("oro_menos:100")["msg"])  # never below 0
        self.assertTrue(self.post("oro_mas:7")["error"])

    def test_gold_is_made_if_the_catalog_lacks_it(self):
        Item.objects.filter(name="Pieza de oro (po)").delete()
        self.player()
        self.assertIn("Tiene 30 po", self.post("recibir", cantidad=30)["msg"])

    def test_unread_notices_are_told_on_logging_in(self):
        Notification.objects.create(campaign=self.corona, recipient=self.carlos, text="Aria ha mejorado su Katana")
        self.carlos.set_password("clave-de-prueba")
        self.carlos.save()
        page = self.client.post(reverse("login"), {"username": "carlos", "password": "clave-de-prueba"}, follow=True)
        self.assertIn("Tienes 1 aviso sin leer", " ".join(str(m) for m in page.context["messages"]))


class WeaponUpgradeTests(DemoData):
    """Game rule 26: a weapon template's numbers are every copy's; a named character's weapon adds its own upgrades,
    handling (+1 to hit, up to +5) and damage (the weapon's step from the table, each)."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from .equipment import normalize_weapons
        normalize_weapons()  # what migration 0042 and cargar_demo do to the fixtures' weapons

    def setUp(self):
        self.katana = Item.objects.get(name="Katana", template__isnull=True)
        self.aria = Character.objects.get(name="Aria")
        self.orc = Character.objects.get(name="Saqueador orco 1")

    def test_the_table_of_steps(self):
        self.assertEqual([rules.damage_step_for(n) for n in (
            "Wakizashi", "Daga", "Escudo ligero", "Revólver", "Katana", "Espada larga", "Lanza de caballería", "Arco Largo",
            "Espada corta", "Nodachi", "Espadón", "Rifle", "Comically big ahh sword", "Bomba", "Mordisco")],
            [2, 2, 2, 2, 3, 3, 3, 3, 2, 4, 4, 4, 5, 0, 0])
        self.assertEqual(self.katana.weapon.damage_per_upgrade, 3)
        self.assertEqual(Item.objects.get(name="Comically big ahh sword", template__isnull=True).weapon.damage_per_upgrade, 5)

    def test_upgrades_at_the_smith(self):
        copy = bespoke.give(self.aria, self.katana)
        weapon, row = copy.weapon, Inventory.objects.get(character=self.aria, item=copy)
        attack = weapon.attacks.first()
        hit, (_, damage) = weapon.to_hit_bonus(self.aria), attack.damage(self.aria)
        self.client.force_login(self.carlos)
        url = self.url("sheet_action", self.aria.pk)
        for _ in range(rules.MAX_HANDLING_UPGRADES + 1):
            response = self.client.post(url, {"accion": "mejora_golpe_mas", "valor": row.pk}, **AJAX)
        self.assertIn("el máximo", response.json()["msg"])
        for _ in range(2):
            self.client.post(url, {"accion": "mejora_dano_mas", "valor": row.pk}, **AJAX)
        weapon.refresh_from_db()
        self.assertEqual((weapon.handling_upgrades, weapon.damage_upgrades), (5, 2))
        self.assertEqual(weapon.to_hit_bonus(self.aria), hit + 5)
        self.assertEqual(weapon.damage_plus(self.aria), 6)  # 2 upgrades of a Katana, +3 each
        self.assertEqual(weapon.damage_text(attack, self.aria), attack.damage_text(self.aria, plus=6))
        self.assertTrue(weapon.damage_text(attack, self.aria).endswith(f"+ {damage + 6}"))
        page = self.client.get(self.url("sheet", self.aria.pk) + "?tab=act").content.decode()
        self.assertIn("Golpe 5/5 · +5", page)
        self.assertIn("Daño 2/5 · +6", page)
        self.assertIn(f"+ {damage + 6}", page)
        self.client.post(url, {"accion": "mejora_dano_menos", "valor": row.pk}, **AJAX)
        weapon.refresh_from_db()
        self.assertEqual(weapon.damage_upgrades, 1)
        # Her player upgrades them too (SmithAndGoldTests); someone else's player does not.
        Character.objects.filter(pk=self.aria.pk).update(player=self.carlos)
        self.assertEqual(self.player().post(url, {"accion": "mejora_golpe_menos", "valor": row.pk}, **AJAX).status_code, 403)

    def test_a_generic_npc_carries_the_catalog_weapon(self):
        copy = bespoke.give(self.orc, self.katana)
        Weapon.objects.filter(item=copy).update(handling_upgrades=3, damage_upgrades=2)
        weapon = Weapon.objects.get(item=copy)
        self.assertEqual(weapon.upgrades_for(self.orc), (0, 0))
        self.assertEqual(weapon.damage_plus(self.orc), 0)
        self.client.force_login(self.carlos)
        row = Inventory.objects.get(character=self.orc, item=copy)
        response = self.client.post(self.url("sheet_action", self.orc.pk), {"accion": "mejora_golpe_mas", "valor": row.pk},
                                    **AJAX)
        self.assertIn("genérico", response.json()["msg"])

    def test_changing_a_template_changes_every_copy(self):
        mine, theirs = bespoke.give(self.aria, self.katana), bespoke.give(self.orc, self.katana)
        Weapon.objects.filter(item=mine).update(handling_upgrades=2, damage_upgrades=1)
        Item.objects.filter(pk=mine.pk).update(name="Katana de Aria")  # renamed: it keeps its name
        attacks = list(self.katana.weapon.attacks.order_by("pk"))
        first, last = attacks[0], attacks[-1]
        self.client.force_login(self.carlos)
        url = self.url("catalog_pieza_edit", self.katana.pk)
        context = self.client.get(url).context
        data = form_data(context["form"], context["weapon_form"], context["attacks"], context["traits"])
        prefix = "ataques-"
        index = {data[f"{prefix}{i}-attack"]: i for i in range(len(attacks))}
        data.update({"to_hit": "5 + dex", "damage_per_upgrade": 4, "description": "Nueva hoja.",
                     f"{prefix}{index[first.pk]}-extra": 20, f"{prefix}{index[last.pk]}-DELETE": "on",
                     f"{prefix}{len(attacks)}-name": "Katana · pomo", f"{prefix}{len(attacks)}-dice": "1d4"})
        response = self.client.post(url, data)
        self.assertEqual(response.status_code, 302, getattr(response, "context", {}) and [
            f.errors for f in [response.context["form"], response.context["weapon_form"], *response.context["attacks"]]])
        self.assertIn("copias también cambian", self.client.get(response["Location"]).content.decode())
        template_attacks = set(self.katana.weapon.attacks.values_list("pk", flat=True))
        for copy in (mine, theirs):
            weapon = Weapon.objects.get(item=copy)
            self.assertEqual((weapon.to_hit, weapon.damage_per_upgrade), ("5 + dex", 4))
            self.assertEqual(set(weapon.attacks.values_list("pk", flat=True)), template_attacks)
            self.assertEqual(Item.objects.get(pk=copy.pk).description, "Nueva hoja.")
        self.assertEqual(Attack.objects.get(pk=first.pk).extra, 20)
        self.assertFalse(Attack.objects.filter(pk=last.pk).exists())
        self.assertTrue(self.katana.weapon.attacks.filter(name="Katana · pomo").exists())
        # Each copy keeps what is its own: its name and its upgrades.
        weapon = Weapon.objects.get(item=mine)
        self.assertEqual((Item.objects.get(pk=mine.pk).name, Item.objects.get(pk=theirs.pk).name), ("Katana de Aria", "Katana"))
        self.assertEqual((weapon.handling_upgrades, weapon.damage_plus(self.aria)), (2, 4))
        # Players do not change the catalog.
        self.assertEqual(self.player().get(url).status_code, 403)

    def test_an_armor_template_moves_its_copies_by_the_same_ap(self):
        mail = Item.objects.filter(template__isnull=True, armor__isnull=False, copies__isnull=False).first()
        piece = mail.copies.first().armor
        Armor.objects.filter(pk=piece.pk).update(ap=F("ap") + 2)  # an upgraded piece
        piece.refresh_from_db()
        before = piece.ap
        self.client.force_login(self.carlos)
        url = self.url("catalog_pieza_edit", mail.pk)
        context = self.client.get(url).context
        data = form_data(context["form"], context["armor_form"], context["traits"])
        data["ap"] = int(data["ap"]) + 3
        self.assertEqual(self.client.post(url, data).status_code, 302)
        piece.refresh_from_db()
        self.assertEqual(piece.ap, before + 3)

    def test_copies_with_numbers_of_their_own_become_variants(self):
        from .equipment import split_weapon_variants
        general = Character.objects.get(name="Lady Morwen")
        own = bespoke.give(general, self.katana)
        Weapon.objects.filter(item=own).update(to_hit="8 + dex")
        # Another copy with the same numbers as the template, but rows of its own.
        same = bespoke.give(self.aria, self.katana)
        clones = []
        for attack in self.katana.weapon.attacks.all():
            clone = Attack.objects.create(name=attack.name, extra=attack.extra, range=attack.range, area=attack.area,
                                          cooldown=attack.cooldown, stat_bonus=attack.stat_bonus)
            clone.dice.set(attack.dice.all())
            clone.armor_damages.set(attack.armor_damages.all())
            clone.effects.set(attack.effects.all())
            clones.append(clone)
        Weapon.objects.get(item=same).attacks.set(clones)
        self.assertEqual(split_weapon_variants(), 1)
        own.refresh_from_db()
        variant = own.template
        self.assertNotEqual(variant.pk, self.katana.pk)
        self.assertEqual((variant.name, variant.weapon.to_hit, variant.bespoke, variant.campaign),
                         ("Katana · Lady Morwen", "8 + dex", True, self.corona))
        self.assertEqual(variant.weapon.damage_per_upgrade, 3)  # its step, the Katana's
        self.assertEqual(Item.objects.get(pk=same.pk).template, self.katana)
        self.assertEqual(set(Weapon.objects.get(item=same).attacks.all()), set(self.katana.weapon.attacks.all()))
        self.assertFalse(Attack.objects.filter(pk__in=[c.pk for c in clones]).exists())  # its own rows, not needed
        # The variant's rows are its own: changing the Katana's never changes it.
        self.assertFalse(set(variant.weapon.attacks.all()) & set(self.katana.weapon.attacks.all()))
        self.assertEqual(split_weapon_variants(), 0)  # nothing left to do
        # The migration does the same.
        migration = importlib.import_module("CampaignManager.migrations.0042_weapon_variants_and_damage_steps")
        migration.forwards(django_apps, None)
        self.assertEqual(Item.objects.get(pk=own.pk).template, variant)


class MasterCatalogTests(DemoData):
    """Game rule 27: masters make, change and delete the pieces of the catalog and the sheets of their campaigns; a
    piece made in a campaign is that campaign's."""

    def setUp(self):
        self.client.force_login(self.carlos)
        self.kioto = Campaign.objects.get(name="Ecos de Kioto")
        # A campaign carlos does not direct, with a master who plays none of the demo's.
        self.other = Campaign.objects.create(name="Otra mesa", start_date=datetime.date(2026, 1, 1))
        self.zoe = User.objects.create_user("zoe", password="x")
        self.other.masters.add(self.zoe)

    def new_weapon(self, name="Hoja de prueba"):
        url = self.url("catalog_new", "armas")
        context = self.client.get(url).context
        data = form_data(context["form"], context["weapon_form"], context["attacks"], context["traits"])
        data.update({"name": name, "to_hit": "2 + dex", "damage_per_upgrade": 3,
                     "ataques-0-name": f"{name} · tajo", "ataques-0-dice": "2d6", "ataques-0-extra": 4})
        return self.client.post(url, data)

    def test_a_weapon_made_in_a_campaign_is_that_campaigns(self):
        self.assertEqual(self.new_weapon().status_code, 302)
        blade = Item.objects.get(name="Hoja de prueba")
        self.assertEqual((blade.campaign, blade.bespoke, blade.weapon.to_hit, blade.weapon.damage_per_upgrade),
                         (self.corona, False, "2 + dex", 3))
        self.assertEqual(blade.weapon.attacks.get().damage_text(), "2d6 + 4")
        self.assertContains(self.player().get(self.url("catalog")), "Hoja de prueba")  # the campaign's players see it
        self.client.force_login(self.carlos)
        self.assertNotContains(self.client.get(reverse("catalog", args=[self.kioto.pk])), "Hoja de prueba")
        # Another campaign's master can neither see it nor change it.
        zoe = self.client_class()
        zoe.force_login(self.zoe)
        self.assertEqual(zoe.get(reverse("catalog_pieza_edit", args=[self.other.pk, blade.pk])).status_code, 404)
        self.assertNotContains(zoe.get(reverse("item_list")), "Hoja de prueba")
        self.assertEqual(zoe.get(reverse("item_detail", args=[blade.pk])).status_code, 404)
        # Players do not make pieces.
        self.assertEqual(self.player().get(self.url("catalog_new", "armas")).status_code, 403)
        # A character of the campaign can carry it; another campaign's sheet is not offered it.
        aria = Character.objects.get(name="Aria")
        self.client.force_login(self.carlos)
        self.client.post(self.url("sheet_action", aria.pk), {"accion": "anadir_objeto", "objeto": blade.pk}, **AJAX)
        self.assertTrue(Inventory.objects.filter(character=aria, item__template=blade).exists())

    def test_a_spell_of_the_campaign(self):
        url = self.url("catalog_new", "conjuros")
        context = self.client.get(url).context
        data = form_data(context["form"], context["attacks"])
        data.update({"name": "Lluvia de ceniza", "level": 2, "casting_time": "1 acción", "duration": "Instantánea",
                     "range": 20, "ataques-0-name": "Ceniza", "ataques-0-dice": "3d6", "ataques-0-scaling": "1d6"})
        self.assertEqual(self.client.post(url, data).status_code, 302)
        spell = Spell.objects.get(name="Lluvia de ceniza")
        self.assertEqual(spell.campaign, self.corona)
        self.assertEqual(spell.attacks.get().damage_text(extra_levels=2), "5d6")
        self.assertIn(spell, Spell.objects.for_campaign(self.corona))
        self.assertNotIn(spell, Spell.objects.for_campaign(self.kioto))
        # Deleting it: whoever knew it forgets it.
        aria = Character.objects.get(name="Aria")
        aria.spells.add(spell)
        delete = self.url("catalog_conjuro_delete", spell.pk)
        self.assertContains(self.client.get(delete), "Lo olvidan: Aria")
        self.client.post(delete)
        self.assertFalse(Spell.objects.filter(name="Lluvia de ceniza").exists())

    def test_deleting_a_piece(self):
        self.new_weapon()
        blade = Item.objects.get(name="Hoja de prueba")
        attack = blade.weapon.attacks.get()
        brom = Character.objects.get(name="Brom")
        copy = bespoke.give(brom, blade)
        delete = self.url("catalog_pieza_delete", blade.pk)
        self.assertContains(self.client.get(delete), "Brom")
        self.assertEqual(self.player().post(delete).status_code, 403)
        self.client.force_login(self.carlos)
        self.client.post(delete)
        self.assertFalse(Item.objects.filter(pk__in=[blade.pk, copy.pk]).exists())
        self.assertFalse(Attack.objects.filter(pk=attack.pk).exists())
        # A general piece someone carries in a campaign the master does not direct stays.
        katana = Item.objects.get(name="Katana", template__isnull=True)
        stranger = Character.objects.create(name="Ronin", hp=10, temp_hp=10, ac=10, strength=10, dexterity=10,
                                            constitution=10, intelligence=10, wisdom=10, charisma=10,
                                            race=Race.objects.first(), char_class=CharacterClass.objects.first())
        stranger.campaigns.add(self.other)
        bespoke.give(stranger, katana)
        page = self.client.get(self.url("catalog_pieza_delete", katana.pk))
        self.assertContains(page, "No puedes borrarlo")
        self.assertContains(page, "Otra mesa")
        self.client.post(self.url("catalog_pieza_delete", katana.pk))
        self.assertTrue(Item.objects.filter(pk=katana.pk).exists())

    def test_deleting_a_sheet(self):
        template = Character.objects.get(name="Saqueador orco")
        copies = list(template.copies.values_list("pk", flat=True))
        delete = self.url("character_delete", template.pk)
        page = self.client.get(delete)
        self.assertContains(page, "Saqueador orco 1")
        self.assertEqual(self.player().post(delete).status_code, 403)
        self.client.force_login(self.carlos)
        self.assertRedirects(self.client.post(delete), self.url("characters"))
        self.assertFalse(Character.objects.filter(pk__in=[template.pk, *copies]).exists())
        # A player's character, deleted by the master; not one that is also in a campaign they do not direct.
        hana = Character.objects.get(name="Hana")
        hana.campaigns.add(self.other)
        kioto_delete = reverse("character_delete", args=[self.kioto.pk, hana.pk])
        self.assertContains(self.client.get(kioto_delete), "No puedes borrarlo")
        self.client.post(kioto_delete)
        self.assertTrue(Character.objects.filter(pk=hana.pk).exists())
        brom = Character.objects.get(name="Brom")
        self.client.post(self.url("character_delete", brom.pk))
        self.assertFalse(Character.objects.filter(pk=brom.pk).exists())
        self.assertContains(self.client.get(self.url("character_edit", Character.objects.get(name="Aria").pk)),
                            self.url("character_delete", Character.objects.get(name="Aria").pk))

    def test_the_master_raises_the_limits_of_a_sheet(self):
        kaida = Character.objects.get(name="Kaida")
        Armor.objects.filter(item__inventory__character=kaida).update(equipped=False)
        self.assertEqual(kaida.max_ap, 0)
        MasterEditTests.edit(self, kaida, level=1, hp=99, temp_hp=120, ap_bonus=6, magic_ap_bonus=2, temp_ap=6, dexterity=60)
        kaida.refresh_from_db()
        self.assertEqual((kaida.level, kaida.hp, kaida.temp_hp, kaida.dexterity), (1, 99, 120, 60))
        self.assertEqual((kaida.max_ap, kaida.max_magic_ap, kaida.temp_ap), (6, 2, 6))
        # The AP on the sheet go up to the new maximum.
        url = self.url("sheet_action", kaida.pk)
        self.client.post(url, {"accion": "ap_quitar", "cantidad": 4}, **AJAX)
        self.client.post(url, {"accion": "ap_restaurar"}, **AJAX)
        kaida.refresh_from_db()
        self.assertEqual(kaida.temp_ap, 6)


class HiddenPiecesAndCategoriesTests(DemoData):
    """Game rule 28 and the catalog's groups: a hidden piece is only the masters' until one of them publishes it (not in
    the catalog, the rules pages, the sheet or the creator for a player); weapons go by category (ranged, light, medium,
    heavy) and items consumable or permanent."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from .equipment import set_weapon_categories
        set_weapon_categories()  # as cargar_demo and migration 0043 leave them (the fixtures have none)
        cls.secret = Item.objects.create(name="Hoja del secreto", campaign=cls.corona, hidden=True,
                                         description="Forjada en el sueño de un dios.")
        weapon = Weapon.objects.create(item=cls.secret, to_hit="3 + dex", category="media", damage_per_upgrade=3)
        weapon.attacks.add(bespoke.save_attack({"name": "Hoja del secreto · tajo", "dice": [(2, 8)], "extra": 9,
                                                "range": 1}))
        cls.secret.effects.add(Effect.objects.get(name="SANGRADO"), through_defaults={"value": 3})

    def master(self):
        self.client.force_login(self.carlos)
        return self.client

    def test_the_categories_by_name_attacks_and_step(self):
        from .equipment import guess_category
        self.assertEqual([rules.weapon_category_for(n) for n in ("Katana", "ESPADA CORTA", "Escudo de vanguardia",
                                                                 "Lanza de caballería", "Arco largo · Ironfist", "Cosa")],
                         ["media", "ligera", "pesada", "media", "distancia", ""])
        house = dict(Weapon.objects.filter(item__template__isnull=True, item__bespoke=False)
                     .values_list("item__name", "category"))
        self.assertEqual((house["Daga"], house["Katana"], house["Kanabo"], house["Guja"], house["Lanza"], house["Revolver"],
                          house["Bomba"], house["Escudo ligero"]),
                         ("ligera", "media", "pesada", "pesada", "media", "distancia", "distancia", "ligera"))
        self.assertNotIn("", house.values())
        # A weapon the table does not know: ranged if it only attacks from afar, else by its step, else medium.
        spell = Weapon.objects.create(item=Item.objects.create(name="Lanza arcana"), to_hit="10 + dex")
        spell.attacks.add(bespoke.save_attack({"name": "Lanza arcana", "dice": [(3, 10)], "range": 40}))
        bite = Weapon.objects.create(item=Item.objects.create(name="Mordisco"), to_hit="3 + str")
        bite.attacks.add(bespoke.save_attack({"name": "Mordisco", "dice": [(1, 8)], "range": 1}))
        heavy = Weapon.objects.create(item=Item.objects.create(name="Martillo raro"), to_hit="str", damage_per_upgrade=4)
        self.assertEqual([guess_category(w) for w in (spell, bite, heavy)], ["distancia", "media", "pesada"])
        # A copy takes its template's.
        copy = Item.objects.get(name="Katana", template__isnull=True).make_copy()
        self.assertEqual(copy.weapon.category, "media")

    def test_players_never_see_a_hidden_piece(self):
        aria = Character.objects.get(name="Aria")
        player = self.player()
        self.assertNotContains(player.get(self.url("catalog")), "Hoja del secreto")
        self.assertNotContains(player.get(self.url("catalog") + "?tipo=rasgos"), "Hoja del secreto")  # nor «Lo tienen»
        self.assertNotContains(player.get(reverse("item_list")), "Hoja del secreto")
        self.assertEqual(player.get(reverse("item_detail", args=[self.secret.pk])).status_code, 404)
        self.assertNotContains(player.get(self.url("sheet", aria.pk) + "?tab=inv"), "Hoja del secreto")
        self.assertNotContains(player.get(self.url("creator") + "?paso=4"), "Hoja del secreto")
        # Nor can a player add it to their sheet by hand.
        response = player.post(self.url("sheet_action", aria.pk), {"accion": "anadir_objeto", "objeto": self.secret.pk},
                               **AJAX)
        self.assertEqual(response.status_code, 404)
        self.assertFalse(Inventory.objects.filter(character=aria, item__template=self.secret).exists())
        # The master sees it everywhere, marked «Oculta», with «Publicar».
        master = self.master()
        page = master.get(self.url("catalog")).content.decode()
        card = page[page.index(f'id="cat-objeto-{self.secret.pk}"'):]
        card = card[:card.index("</details>")]
        self.assertIn(">Oculta</span>", card[:card.index("</summary>")])
        self.assertIn(">Publicar</button>", card)
        self.assertContains(master.get(reverse("item_list")), "Hoja del secreto")
        self.assertEqual(master.get(reverse("item_detail", args=[self.secret.pk])).status_code, 200)
        # A master of another campaign does not.
        zoe = User.objects.create_user("zoe", password="x")
        Campaign.objects.create(name="Otra mesa", start_date=datetime.date(2026, 1, 1)).masters.add(zoe)
        self.client.force_login(zoe)
        self.assertNotContains(self.client.get(reverse("item_list")), "Hoja del secreto")
        self.assertEqual(self.client.get(reverse("item_detail", args=[self.secret.pk])).status_code, 404)

    def test_the_master_publishes_and_hides_it(self):
        url = self.url("catalog_pieza_visibility", self.secret.pk)
        self.assertEqual(self.player().post(url, {"oculta": "0"}).status_code, 403)
        master = self.master()
        self.assertRedirects(master.get(url), self.url("catalog") + f"?tipo=armas&cat=media#cat-objeto-{self.secret.pk}",
                             fetch_redirect_response=False)
        master.post(url, {"oculta": "0"}, follow=True)  # followed: its message is not left for the next page
        self.secret.refresh_from_db()
        self.assertFalse(self.secret.hidden)
        page = self.player().get(self.url("catalog")).content.decode()
        self.assertIn("Hoja del secreto", page)
        self.assertNotIn(">Oculta</span>", page)
        self.master().post(url, {"oculta": "1"}, follow=True)
        self.secret.refresh_from_db()
        self.assertTrue(self.secret.hidden)
        self.assertNotContains(self.player().get(self.url("catalog")), "Hoja del secreto")
        # And from its form, with its category.
        master = self.master()
        edit = self.url("catalog_pieza_edit", self.secret.pk)
        context = master.get(edit).context
        self.assertEqual(context["weapon_form"]["category"].initial, "media")
        data = form_data(context["form"], context["weapon_form"], context["attacks"], context["traits"])
        data.pop("hidden", None)  # the box unticked: published
        data["category"] = "pesada"
        self.assertEqual(master.post(edit, data).status_code, 302)
        self.secret.refresh_from_db()
        self.assertEqual((self.secret.hidden, self.secret.weapon.category), (False, "pesada"))

    def test_weapons_by_category_and_items_consumable_or_permanent(self):
        context = self.player().get(self.url("catalog")).context
        self.assertEqual([g["key"] for g in context["groups"]], ["distancia", "ligera", "media", "pesada"])
        self.assertEqual([c["key"] for c in context["group_chips"]], ["", "distancia", "ligera", "media", "pesada"])
        self.assertEqual(context["group_chips"][0]["count"], sum(len(g["cards"]) for g in context["groups"]))
        names = {g["key"]: [c["name"] for c in g["cards"]] for g in context["groups"]}
        self.assertIn("Daga", names["ligera"])
        self.assertIn("Arco Largo", names["distancia"])
        self.assertIn("Kanabo", names["pesada"])
        # One group alone, by AJAX too.
        context = self.player().get(self.url("catalog") + "?tipo=armas&cat=ligera").context
        self.assertEqual([g["key"] for g in context["groups"]], ["ligera"])
        self.assertNotIn("Katana", [c["name"] for c in context["cards"]])
        html = self.player().get(self.url("catalog") + "?tipo=armas&cat=pesada", **AJAX).json()["html"]
        self.assertIn('id="grupo-armas-pesada"', html)
        self.assertNotIn('id="grupo-armas-ligera"', html)
        # Items: consumables and permanent ones.
        context = self.player().get(self.url("catalog") + "?tipo=objetos").context
        groups = {g["key"]: [c["name"] for c in g["cards"]] for g in context["groups"]}
        self.assertEqual(list(groups), ["consumibles", "permanentes"])
        self.assertIn("Poción de curación", groups["consumibles"])
        self.assertIn("Cuerda", groups["permanentes"])
        # A master's new piece starts in the group being looked at.
        master = self.master()
        context = master.get(self.url("catalog") + "?tipo=armas&cat=distancia").context
        self.assertTrue(context["new_url"].endswith("?cat=distancia"))
        self.assertEqual(master.get(context["new_url"]).context["weapon_form"]["category"].initial, "distancia")
        new_item = master.get(self.url("catalog_new", "objetos") + "?cat=consumibles").context["form"]
        self.assertTrue(new_item.initial["consumable"])


@almacen_temporal()
class UniqueWeaponsTests(TestCase):
    """«cargar_armas_unicas»: the 37 unique weapons of the master's sheet, hidden in a campaign's catalog, with their
    numbers, attacks, traits, texts and pictures; and the photos of the house weapons («fotos_armas»)."""
    fixtures = ["datos_iniciales_srd", "armas_caseras"]

    @classmethod
    def setUpTestData(cls):
        cls.campaign = Campaign.objects.create(name="Infinity Blade", start_date=datetime.date(2026, 1, 1))

    def load(self, *args):
        out = io.StringIO()
        call_command("cargar_armas_unicas", *args, stdout=out)
        return out.getvalue()

    def photo(self, url):
        return Objeto.objects.get(pk=id_de_url(url)).nombre_original

    def test_they_are_loaded_hidden_in_the_campaign(self):
        self.assertIn("37 nuevas (ocultas a los jugadores)", self.load())
        unique = Item.objects.filter(campaign=self.campaign, template__isnull=True)
        self.assertEqual(unique.count(), 37)
        self.assertEqual(set(unique.values_list("hidden", "bespoke")), {(True, False)})
        sword = Weapon.objects.get(item__name="Espada del infinito")
        self.assertEqual((sword.to_hit, sword.category, sword.damage_per_upgrade), ("6 + dex", "media", 0))
        attacks = {a.name: a for a in sword.attacks.all()}
        self.assertEqual(attacks["Espada del infinito · pierce · 2 manos"].damage_text(), "2d10 + 24")
        unmake = attacks["Espada del infinito · Unmake"]
        self.assertEqual((unmake.damage_text(), unmake.cooldown), ("5d20 + 25", 10))
        self.assertEqual([str(d) for d in unmake.armor_damages.all()], ["Penetrante 3"])
        self.assertEqual({(e.effect.name, e.value) for e in sword.item.itemeffect_set.select_related("effect")},
                         {("EMPUJE", 1), ("RIPOSTA", None)})
        self.assertIn("Está en el tope: no admite más mejoras.", sword.item.description)
        self.assertIn("Lore: La forjó Galath", sword.item.description)
        self.assertEqual(self.photo(sword.item.image), "espada_del_infinito.jpg")
        # A relic of 3 upgrades admits 2 more; the Vile pieces carry the Arsenal's text; one without a picture of its own
        # shows its base weapon's.
        vile = Item.objects.get(name="Hoja Vil")
        self.assertIn("Admite 2 mejoras más", vile.description)
        self.assertIn("Arsenal del Vil (Hoja Vil, Maza Vil, Espina Vil, Escudo Vil). Con 2 piezas", vile.description)
        spear = Weapon.objects.get(item__name="Lanza del Infinito")
        self.assertEqual((spear.category, spear.damage_per_upgrade, self.photo(spear.item.image)), ("media", 3, "lanza.jpg"))
        self.assertEqual({a.range for a in spear.attacks.all()}, {2})
        blunt = Attack.objects.get(name="Gemalida · blunt · 1 mano")
        self.assertEqual((blunt.damage_text(Character(strength=16)), blunt.range), ("11", 2))
        self.assertEqual(Weapon.objects.get(item__name="Huesos de Pez").category, "distancia")
        self.assertEqual(Attack.objects.get(name="Kusarigama de la Onryō · blunt · 1 mano (cadena)").range, 6)
        # The house weapons got their photos too.
        katana = Item.objects.get(name="Katana", template__isnull=True)
        self.assertEqual(self.photo(katana.image), "katana.jpg")
        self.assertEqual(self.photo(Item.objects.get(name="Sable occidental").image), "sable_europeo.jpg")

    def test_it_runs_again_and_keeps_what_the_master_did(self):
        self.load()
        sword = Item.objects.get(name="Espada del infinito")
        Item.objects.filter(pk=sword.pk).update(hidden=False, description="Cambiada")
        uploaded = Objeto.objects.count()
        self.assertIn("0 nuevas (ocultas a los jugadores), 0 reescritas, 37 que ya estaban", self.load())
        self.assertEqual(Objeto.objects.count(), uploaded)  # nothing uploaded again
        sword.refresh_from_db()
        self.assertEqual(sword.description, "Cambiada")
        attacks = Attack.objects.count()
        self.assertIn("37 reescritas", self.load("--actualizar"))
        sword.refresh_from_db()
        self.assertFalse(sword.hidden)  # published, it stays so
        self.assertIn("Muerte verdadera", sword.description)
        self.assertEqual(Attack.objects.count(), attacks)  # its old attack rows go

    def test_the_photos_of_the_house_weapons(self):
        from .equipment import set_weapon_categories
        from .weapon_photos import base_for
        self.assertEqual(base_for("Katana de general", "media"), "Katana")
        self.assertEqual(base_for("Arco largo · Ironfist", "distancia"), "Arco largo")
        self.assertEqual(base_for("Odachi en llamas", "pesada"), "Nodachi")
        self.assertEqual(base_for("Powerful Spark bomb"), "Powerfull Spark ahh bomb")
        self.assertIsNone(base_for("Lanza arcana", "distancia"))  # a spell, not a spear
        self.assertIsNone(base_for("Mordisco", "media"))
        set_weapon_categories()
        call_command("imagenes_catalogo", stdout=io.StringIO())  # the icons first, as cargar_demo does
        katana = Item.objects.get(name="Katana", template__isnull=True)
        copy = katana.make_copy()
        chosen = Item.objects.get(name="Daga", template__isnull=True)
        Item.objects.filter(pk=chosen.pk).update(image="https://ejemplo.org/mi-daga.png")
        out = io.StringIO()
        call_command("fotos_armas", stdout=out)
        katana.refresh_from_db()
        copy.refresh_from_db()
        self.assertEqual(self.photo(katana.image), "katana.jpg")
        self.assertEqual(copy.image, katana.image)  # the copy showed the icon: it takes the photo
        self.assertEqual(Item.objects.get(pk=chosen.pk).image, "https://ejemplo.org/mi-daga.png")  # chosen: it stays
        self.assertTrue(Item.objects.get(name="Alfanje").image.startswith("https://game-icons.net/"))  # no photo: its icon
        call_command("fotos_armas", stdout=out)
        self.assertIn("Fotos nuevas: 0 armas del catálogo y 0 copias.", out.getvalue().splitlines()[-1])


class FactionTests(DemoData):
    """Game rule 29: «Personajes» shows the campaign's NPCs and the NPC templates by faction (a world page of the
    category «Facción»), then «Conocidos» (friendly persons without one) and «Sin facción»; the master gives each its
    faction and says whether it is friendly; «Turnos» groups and searches the ones to add the same way."""

    def setUp(self):
        self.client.force_login(self.carlos)
        self.guild = Page.objects.create(campaign=self.corona, title="Gremio de la Ceniza", category="faccion")
        self.npcs = list(Character.objects.filter(campaigns=self.corona, is_npc=True).order_by("pk"))

    def settings(self, character, **data):
        return self.client.post(self.url("character_settings", character.pk), data)

    def groups(self, key="npc_groups"):
        context = self.client.get(self.url("characters")).context
        return {g["key"]: [getattr(r, "name", None) or r["character"].name for r in g["rows"]] for g in context[key]}

    def test_the_master_gives_a_faction_and_the_list_goes_by_them(self):
        member, friend, other = self.npcs[0], self.npcs[1], self.npcs[2]
        self.settings(member, faccion=str(self.guild.pk))
        self.settings(friend, unico="1", amistoso="1")
        member.refresh_from_db()
        friend.refresh_from_db()
        self.assertEqual((member.faction, friend.friendly, friend.unique_person), (self.guild, True, True))
        groups = self.groups()
        self.assertEqual(list(groups)[0], f"faccion-{self.guild.pk}")
        self.assertIn(member.name, groups[f"faccion-{self.guild.pk}"])
        self.assertIn(friend.name, groups["conocidos"])
        self.assertIn(other.name, groups["sin-faccion"])
        # A friendly generic NPC has no faction of its own: «Sin facción».
        self.settings(friend, unico="0")
        self.assertIn(friend.name, self.groups()["sin-faccion"])
        # The page shows each group folding, with the faction's selector on each row.
        page = self.client.get(self.url("characters")).content.decode()
        self.assertIn(f'<details id="pnj-faccion-{self.guild.pk}" class="grupo-faccion" data-recordar', page)
        self.assertIn(f'<option value="{self.guild.pk}" selected>Gremio de la Ceniza</option>', page)
        # Another campaign's faction is not given; an empty one takes it away.
        foreign = Page.objects.create(campaign=Campaign.objects.get(name="Ecos de Kioto"), title="Otra", category="faccion")
        self.settings(member, faccion=str(foreign.pk))
        member.refresh_from_db()
        self.assertIsNone(member.faction)
        # The search finds them by their faction too.
        self.settings(member, faccion=str(self.guild.pk))
        context = self.client.get(self.url("characters") + "?q=ceniza").context
        self.assertIn(member.name, [c.name for c in context["npcs"]])
        # Players see none of it.
        self.assertNotContains(self.player().get(self.url("characters")), "Gremio de la Ceniza")
        self.assertEqual(self.player().post(self.url("character_settings", member.pk), {"faccion": ""}).status_code, 403)

    def test_a_new_faction_and_a_copy_keeps_it(self):
        self.client.post(self.url("faction_new"), {"nombre": "Hermandad del Puerto"})
        faction = Page.objects.get(campaign=self.corona, title="Hermandad del Puerto")
        self.assertEqual((faction.category, faction.revealed), ("faccion", False))
        self.client.post(self.url("faction_new"), {"nombre": "Hermandad del Puerto"})
        self.assertEqual(Page.objects.filter(title="Hermandad del Puerto").count(), 1)
        self.assertEqual(self.player().post(self.url("faction_new"), {"nombre": "X"}).status_code, 403)
        self.client.force_login(self.carlos)
        template = npc_templates_for(self.corona).filter(unique_person=False).first()
        self.settings(template, faccion=str(faction.pk), amistoso="1")
        template.refresh_from_db()
        copy = template.make_copy(campaigns=[self.corona])
        self.assertEqual((copy.faction, copy.friendly), (faction, True))
        self.assertIn(template.name, self.groups("template_groups")[f"faccion-{faction.pk}"])

    def test_turns_add_by_faction_with_a_search(self):
        member = self.npcs[0]
        self.settings(member, faccion=str(self.guild.pk))
        response = self.client.get(self.url("turns"))
        html = response.content.decode()
        if not response.context.get("add_npc_groups"):
            self.skipTest("no fight going on in the demo")
        # The bestiary: a card for each one, under its faction, and a search over the cards.
        self.assertIn('data-filtrar-en="#bestiario"', html)
        self.assertIn("Gremio de la Ceniza", [g["title"] for g in response.context["bestiary_groups"]])
        from .catalog_images import name_key
        search = name_key(" ".join([member.name, "Gremio de la Ceniza"] + ([member.char_class.name] if member.char_class_id else [])))
        self.assertIn('class="bestia" data-buscar="' + search + '"', html)


class MoreSidesTests(DemoData):
    """Game rule 30: a fight has two sides, and the master adds more (up to six), names them, moves fighters to them and
    takes them away; by sides, the phases go from one side to the next, starting with the one that attacks first. The
    table shows them two by two, in rows. (The demo fight: Kaida 19, Saqueador orco 1 15, Brom 12, Aria 10 and
    Saqueador orco 2 6, Kaida's turn.)"""
    setUp, act, actor, ONE_BY_ONE = SideTurnsTests.setUp, SideTurnsTests.act, SideTurnsTests.actor, SideTurnsTests.ONE_BY_ONE

    def test_sides_are_added_named_moved_to_and_taken_away(self):
        context = self.client.get(self.url("turns")).context
        self.assertEqual([s["key"] for s in context["sides"]], ["grupo", "enemigos"])
        self.assertFalse(context["many_sides"])
        self.assertIn("Bandidos", self.act(accion="bando_anadir", nombre="Bandidos").json()["msg"])
        self.act(accion="bando_anadir")
        self.encounter.refresh_from_db()
        self.assertEqual(self.encounter.extra_sides, [{"key": "bando-3", "name": "Bandidos"},
                                                      {"key": "bando-4", "name": "Bando 4"}])
        self.act(accion="bando_nombre", bando="bando-4", nombre="Lobos")
        self.assertIn("Lobos", self.act(accion="lado", combatiente=self.orc2.pk, bando="bando-4").json()["msg"])
        self.act(accion="lado", combatiente=self.orc1.pk, bando="bando-3")
        context = self.client.get(self.url("turns")).context
        self.assertTrue(context["many_sides"])
        self.assertEqual([[s["name"] for s in pair] for pair in context["side_rows"]],
                         [["El grupo", "Los enemigos"], ["Bandidos", "Lobos"]])
        self.assertEqual([r["c"].display_name for r in context["sides"][3]["rows"]], ["Saqueador orco 2"])
        page = self.client.get(self.url("turns")).content.decode()
        self.assertIn('class="bando extra bando-4"', page)
        self.assertIn('<select id="lado-%d" name="bando"' % self.kaida.pk, page)
        # Players cannot touch the sides.
        self.assertEqual(self.act(self.player(), accion="bando_anadir").status_code, 403)
        self.client.force_login(self.carlos)
        # The two sides every fight has cannot go; an extra one can, and its fighters go back.
        self.assertTrue(self.act(accion="bando_quitar", bando="enemigos").json()["error"])
        self.assertIn("vuelve", self.act(accion="bando_quitar", bando="bando-4").json()["msg"])
        self.orc2.refresh_from_db()
        self.assertEqual(self.orc2.side, "")
        # Up to six.
        for _ in range(3):
            self.act(accion="bando_anadir")
        self.assertTrue(self.act(accion="bando_anadir").json()["error"])
        self.encounter.refresh_from_db()
        self.assertEqual(len(self.encounter.side_keys()), 6)

    def test_by_sides_the_phases_go_from_side_to_side(self):
        self.act(accion="bando_anadir", nombre="Bandidos")
        self.act(accion="lado", combatiente=self.orc1.pk, bando="bando-3")
        self.assertIn("Ataca primero Bandidos", self.act(accion="primero", bando="bando-3").json()["msg"])
        self.assertEqual(self.actor(), self.orc1)
        context = self.client.get(self.url("turns")).context
        self.assertEqual((context["phase_label"], context["after_label"]), ("Turno de Bandidos", "el grupo"))
        # Its phase over, the party's, then the enemies'.
        self.assertIn("Turno del grupo", self.act(accion="siguiente").json()["msg"])
        for _ in range(2):
            self.act(accion="siguiente")
        self.assertIn("Turno de los enemigos", self.act(accion="siguiente").json()["msg"])
        self.assertEqual(self.actor(), self.orc2)
        msg = self.act(accion="siguiente").json()["msg"]  # a new round: the side that attacks first again
        self.assertTrue(msg.startswith("Ronda "))
        self.assertIn("Turno de Bandidos: Saqueador orco 1", msg)

    def test_a_fighter_joins_the_side_chosen(self):
        self.act(accion="bando_anadir", nombre="Bandidos")
        self.assertIn("Bando: Bandidos", self.act(accion="anadir", nombre="Bandolero", vida=12, bando="bando-3").json()["msg"])
        bandit = Combatant.objects.get(encounter=self.encounter, name="Bandolero")
        self.assertEqual(bandit.side, "bando-3")
        # With more than two sides, the bestiary asks once where they go: a chip for each side, and every card's form
        # carries the choice (editores.js fills its «bando» as it is sent).
        page = self.client.get(self.url("turns")).content.decode()
        self.assertIn("data-bando-bestiario", page)
        self.assertIn('<input type="radio" name="bando-bestiario" value="bando-3">', page)
        self.assertIn('<input type="hidden" name="bando" value="">', page)


class PhoneAndTabletTests(DemoData):
    """Phones and tablets: the header's menu is one panel with everything (the sections, the campaigns, the account);
    the timeline always across, with zoom and full screen; the catalog's groups fold; each side of a fight scrolls inside
    itself; on «Inicio» the party comes before the map and the events; the paper sheet's tables carry their columns'
    names on each cell, to become rows on a narrow box. What shows where is CSS (mesa.css); here, that the HTML has it."""

    def menu(self, response):
        page = response.content.decode()
        start = page.index('<details class="menu-movil"')
        return page[start:page.index("</details>", start)]

    def test_the_menu_has_every_section_the_campaigns_and_the_account(self):
        response = self.player().get(self.url("world"))
        menu = self.menu(response)
        for name in ("home", "diary", "world", "catalog", "rumours", "map", "characters", "turns"):
            self.assertIn(f'href="{self.url(name)}"', menu)
        self.assertIn(f'href="{self.url("world")}" aria-current="page"', menu)
        for campaign in user_campaigns(self.lucia):
            self.assertIn(f'href="{reverse("home", args=[campaign.pk])}"', menu)
        self.assertIn(reverse("campaign_new"), menu)
        self.assertIn(f'action="{reverse("logout")}"', menu)
        self.assertIn(f'href="{reverse("index")}"', menu)
        self.assertNotIn("boton-menu", response.content.decode())  # the old folding menu is gone
        self.assertContains(response, '<small class="marca-campana">La Corona de Ceniza</small>', html=True)

    def test_without_a_session_there_is_no_menu(self):
        self.assertNotContains(self.client.get(reverse("login")), "data-menu-movil")

    def test_the_timeline_is_always_across_with_zoom_and_full_screen(self):
        page = self.player().get(self.url("diary_timeline")).content.decode()
        self.assertNotIn("tl-lista", page)  # no list instead of the line, on any screen
        window = page[page.index('<div class="tl-ventana"'):]
        self.assertIn('data-pantalla="linea"', window[:200])
        for action in ("menos", "normal", "mas", "pantalla", "salir"):
            self.assertIn(f'data-linea-accion="{action}"', window)
        # The line and the detail of the event chosen, both in the window (the full screen shows them together).
        self.assertLess(window.index('class="tl-marco"'), window.index('id="detalle-suceso"'))

    def test_the_catalog_groups_fold(self):
        from .equipment import set_weapon_categories
        set_weapon_categories()  # as cargar_demo and migration 0043 leave them (the fixtures have none)
        html = self.player().get(self.url("catalog") + "?tipo=armas").content.decode()
        for key in ("distancia", "ligera", "media", "pesada"):
            tag = re.search(rf'<details id="grupo-armas-{key}"[^>]*>', html).group(0)
            self.assertIn("data-recordar", tag)  # remembered on each device
            self.assertNotIn(" open", tag)  # shut at first, as the factions
        # One group alone (a chip chosen): open, by AJAX too.
        html = self.player().get(self.url("catalog") + "?tipo=armas&cat=pesada", **AJAX).json()["html"]
        tag = re.search(r'<details id="grupo-armas-pesada"[^>]*>', html).group(0)
        self.assertIn(" open", tag)
        self.assertNotIn("data-recordar", tag)

    def test_each_side_scrolls_inside_itself(self):
        self.client.force_login(self.carlos)
        response = self.client.get(self.url("turns"))
        for side in response.context["sides"]:
            self.assertContains(response, f'id="cartas-{side["key"]}" class="cartas caja-scroll"')

    def test_the_party_goes_before_the_map_and_the_events_on_a_phone(self):
        page = self.player().get(self.url("home")).content.decode()
        for name in ("inicio-columnas", "inicio-grupo", "inicio-sucesos", "inicio-mapa", "inicio-ultimo"):
            self.assertIn(name, page)
        css = (Path(__file__).parent / "static" / "css" / "mesa.css").read_text(encoding="utf-8")
        order = {name: int(re.search(rf"\.inicio-columnas \.{name}{{order:(\d+)}}", css).group(1))
                 for name in ("inicio-grupo", "inicio-sucesos", "inicio-mapa")}
        self.assertLess(order["inicio-grupo"], order["inicio-sucesos"])
        self.assertLess(order["inicio-grupo"], order["inicio-mapa"])

    def test_the_paper_sheet_names_the_column_of_each_cell(self):
        self.carlos.sheet_view = User.SheetView.FICHA
        self.carlos.save(update_fields=["sheet_view"])
        self.client.force_login(self.carlos)
        aria = Character.objects.get(name="Aria")
        page = self.client.get(self.url("sheet", aria.pk)).content.decode()
        for label in ("Golpe", "Daño", "Alcance", "Usos", "Nivel", "Duración"):
            self.assertIn(f'data-label="{label}"', page)
        self.assertIn('class="hoja-celda-nombre"', page)


class MessageMarksTests(TestCase):
    """How a message of a scene is written (wiki.message), as in Discord."""

    def test_the_marks(self):
        from .wiki import message
        self.assertEqual(str(message("**negrita**, *cursiva*, _subrayado_, -tachado- y ***ambas***")),
                         "<b>negrita</b>, <i>cursiva</i>, <u>subrayado</u>, <s>tachado</s> y <b><i>ambas</i></b>")
        # Marks only right against words: a hyphen in a roll or a word, an asterisk between spaces, stay as they are.
        self.assertEqual(str(message("1d20-2, sub-especie, a - b, snake_case, 2 * 3")),
                         "1d20-2, sub-especie, a - b, snake_case, 2 * 3")
        self.assertEqual(str(message("# Grande\r\n-# un susurro\nnormal")),
                         '<span class="msg-grande">Grande</span>\n<span class="msg-susurro">un susurro</span>\nnormal')
        # Everything else is escaped, and the links keep their words (and their URLs untouched by the marks).
        self.assertEqual(str(message("<b>x</b> [[aldea-de_harunori|la *aldea*]]")), "&lt;b&gt;x&lt;/b&gt; la *aldea*")


@almacen_temporal()
class MessagesAndCombatInfoTests(DemoData):
    """A scene's messages carry pictures and marks, and Inicio shows the last one with who wrote it. In a fight, «Más
    información» opens what a card's fighter has, as far as the reader knows it (oculto, desconocido, conocido)."""

    def setUp(self):
        from .models import Scene
        self.scene = Scene.objects.filter(campaign=self.corona, participants__player=self.lucia, is_open=True).first()
        self.mine = self.scene.participants.filter(player=self.lucia).first()

    def write(self, text, *files):
        self.client.force_login(self.lucia)
        return self.client.post(self.url("diary_post", self.scene.pk),
                                {"as_who": self.mine.pk, "text": text, "imagenes": list(files)},
                                HTTP_X_REQUESTED_WITH="XMLHttpRequest")

    def test_a_message_with_pictures_and_marks(self):
        response = self.write("**¡Al ataque!**", png_upload("mapa.png"), png_upload("escudo.png"))
        self.assertFalse(response.json()["error"])
        post = Post.objects.filter(scene=self.scene).latest("created_at", "id")
        self.assertEqual(post.images.count(), 2)
        html = response.json()["html"]
        self.assertIn("<b>¡Al ataque!</b>", html)
        self.assertIn(f'<img src="{post.images.first().url}"', html)
        # A picture alone is a message; nothing at all is not.
        self.assertFalse(self.write("", png_upload()).json()["error"])
        self.assertTrue(self.write("   ").json()["error"])

    def test_inicio_shows_the_last_message_and_who_wrote_it(self):
        self.mine.portrait = "https://ejemplo.org/retrato.png"
        self.mine.save(update_fields=["portrait"])
        self.write("Nos vemos en *el puerto*.")
        page = self.player().get(self.url("home")).content.decode()
        card = page[page.index('class="tarjeta inicio-escribir"'):]
        card = card[:card.index("</article>")]
        self.assertIn(self.mine.name, card)
        self.assertIn("Nos vemos en <i>el puerto</i>.", card)
        self.assertIn('src="https://ejemplo.org/retrato.png"', card)
        self.assertNotIn("Te toca escribir", page)
        self.assertNotIn("Estás al día", page)

    def test_more_information_as_far_as_the_players_know(self):
        encounter = Encounter.objects.get(campaign=self.corona, active=True)
        enemy = Combatant.objects.filter(encounter=encounter, character__is_npc=True).select_related("character").first()
        npc = enemy.character
        info = self.url("turns_info", enemy.pk)
        ajax = {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest"}
        # The card has the button for everyone.
        self.assertIn(f'href="{info}" data-info-combate', self.player().get(self.url("turns"), **ajax).json()["html"])
        # Unknown (by default): the players see how it looks, not what it has.
        npc.hidden, npc.known = False, False
        npc.save(update_fields=["hidden", "known"])
        html = self.player().get(info, **ajax).json()["html"]
        self.assertIn(enemy.display_name, html)
        self.assertNotIn("Armas y ataques", html)
        # Hidden: not even that.
        self.client.force_login(self.carlos)
        self.assertEqual(self.client.post(info, {"conocimiento": "oculto"}, **ajax).status_code, 200)
        html = self.player().get(info, **ajax).json()["html"]
        self.assertNotIn(enemy.display_name, html)
        self.assertIn("???", html)
        # Known: its weapons, attacks and abilities.
        self.client.force_login(self.carlos)
        self.client.post(info, {"conocimiento": "conocido"}, **ajax)
        npc.refresh_from_db()
        self.assertEqual((npc.hidden, npc.known), (False, True))
        html = self.player().get(info, **ajax).json()["html"]
        self.assertIn("Armas y ataques", html)
        self.assertIn("Habilidades", html)
        # Only the master says what the players know.
        self.assertEqual(self.player().post(info, {"conocimiento": "oculto"}, **ajax).status_code, 403)
        # «Personajes»: the master's list of NPCs says it, and changes it.
        self.client.force_login(self.carlos)
        self.client.post(self.url("character_settings", npc.pk), {"conocimiento": "desconocido"})
        npc.refresh_from_db()
        self.assertEqual((npc.hidden, npc.known), (False, False))


class MergePagesTests(TestCase):
    """fusionar_paginas: a page of the world twice in a campaign stays once, with all the lore of both."""

    def test_the_smaller_goes_into_the_bigger(self):
        campaign = Campaign.objects.create(name="Prueba", start_date=datetime.date(2026, 1, 1))
        big = Page.objects.create(campaign=campaign, title="Koto", body="Ciudad portuaria del sur, con murallas de piedra negra.", revealed=False)
        small = Page.objects.create(campaign=campaign, title="koto ", body="Tiene un faro.", secret="El faro miente.",
                                    revealed=True)
        inside = Page.objects.create(campaign=campaign, title="El faro", parent=small)
        other = Page.objects.create(campaign=campaign, title="Rontal")
        out = io.StringIO()
        call_command("fusionar_paginas", stdout=out)
        self.assertTrue(Page.objects.filter(pk=small.pk).exists())  # without --aplicar, nothing changes
        call_command("fusionar_paginas", "--aplicar", stdout=out)
        self.assertFalse(Page.objects.filter(pk=small.pk).exists())
        big.refresh_from_db()
        self.assertEqual(big.body, "Ciudad portuaria del sur, con murallas de piedra negra.\n\nTiene un faro.")
        self.assertEqual(big.secret, "El faro miente.")
        self.assertTrue(big.revealed)
        inside.refresh_from_db()
        self.assertEqual(inside.parent, big)
        self.assertTrue(Page.objects.filter(pk=other.pk).exists())


class UniqueSkillCardTests(DemoData):
    """A unique skill shows as a card by its parts (dynamics.skill_parts): the rule of the game it breaks, its steps and
    how it is beaten. «Habilidades únicas» gathers them: the bosses' for the master, who is told what each still lacks
    to make its fight unique; and the fight reminds the master of each one's on its card."""

    BOSS = ("Rompe una regla: eliges a quién atacas.\n"
            "· Mientras tenga soldados a 10 m, el daño se reparte entre todos.\n"
            "· Orden real: un soldado se pone delante.\n"
            "· Reacción, 2 por ronda: el rey se aparta del golpe.\n"
            "· En mesa: una ficha junto a cada soldado.\n"
            "· Contra: separarlo de su ejército.")

    def boss(self, text=BOSS):
        from .models import UniqueSkill
        encounter = Encounter.objects.get(campaign=self.corona, active=True)
        fighter = next(c for c in Combatant.objects.filter(encounter=encounter, character__is_npc=True,
                                                           character__in_party="").select_related("character")
                       if not c.character.copies.exists() and not c.character.friendly)
        UniqueSkill.objects.filter(character=fighter.character).delete()
        UniqueSkill(character=fighter.character).approve("El rey nunca está solo", text)
        return fighter

    def test_the_parts_of_a_skill(self):
        from .dynamics import skill_parts
        parts = skill_parts(self.BOSS)
        self.assertEqual(parts["rule"], "Eliges a quién atacas")
        self.assertEqual(parts["counter"], "Separarlo de su ejército.")
        # «Orden real» is a label, not how it is used; «Reacción, 2 por ronda» opens its line, so it is.
        self.assertEqual([s["label"] for s in parts["steps"]], ["", "Orden real", "Reacción, 2 por ronda"])
        self.assertEqual(parts["chips"], ["Reacción", "2 por ronda"])
        self.assertTrue(parts["shaped"])
        # A party's skill in one paragraph is all summary; «si es pasiva» is not a passive one.
        plain = skill_parts("Cada turno en el que le atacan, su CA sube +1. Pasiva, durante todo el combate.")
        self.assertEqual((plain["rule"], plain["steps"], plain["chips"]), ("", [], ["Pasiva"]))
        self.assertFalse(plain["shaped"])
        self.assertEqual(skill_parts("· Si es pasiva, se apaga.")["chips"], [])

    def test_the_gallery_for_the_master_and_for_the_players(self):
        fighter = self.boss()
        name = fighter.character.name
        self.client.force_login(self.carlos)
        page = self.client.get(self.url("dynamics")).content.decode()
        self.assertIn("Jefes y enemigos con nombre", page)
        self.assertIn("Chuleta: la regla que rompe cada jefe", page)
        self.assertIn('<s class="dinamica-regla-texto">Eliges a quién atacas</s>', page)
        self.assertIn("Cómo se le gana", page)
        self.assertNotIn("le falta", page)
        # Without its rule and its counter, the master is told what it lacks.
        self.boss("Recibe la mitad del daño.")
        page = self.client.get(self.url("dynamics")).content.decode()
        self.assertIn("Para que su combate sea único y se lleve a mano, le falta", page)
        # Players: only the enemies they know.
        fighter.character.hidden, fighter.character.known = False, False
        fighter.character.save(update_fields=["hidden", "known"])
        self.assertNotIn(name, self.player().get(self.url("dynamics")).content.decode())
        fighter.character.known = True
        fighter.character.save(update_fields=["known"])
        page = self.player().get(self.url("dynamics")).content.decode()
        self.assertIn("Enemigos que conocéis", page)
        self.assertIn(name, page)
        self.assertNotIn("Para que su combate sea único", page)

    def test_the_sheet_the_box_and_the_card_in_the_fight(self):
        fighter = self.boss()
        self.client.force_login(self.carlos)
        sheet = self.client.get(self.url("sheet", fighter.character.pk) + "?tab=feats").content.decode()
        self.assertIn("dinamica-regla-texto", sheet)
        ajax = {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest"}
        info = self.client.get(self.url("turns_info", fighter.pk), **ajax).json()["html"]
        self.assertIn("Cómo se le gana", info)
        # The master's card in the fight: its skill and the rule it breaks. Not for the players.
        turns = self.client.get(self.url("turns"), **ajax).json()["html"]
        self.assertIn('class="carta-dinamica"', turns)
        self.assertIn("<s>Eliges a quién atacas</s>", turns)
        self.assertNotIn('class="carta-dinamica"', self.player().get(self.url("turns"), **ajax).json()["html"])


class GimmickTests(DemoData):
    """A unique skill is written by its parts, so it comes out as a gimmick to run by hand: the rule of the game it
    breaks, what it does, its steps, how to run it at the table and how it is beaten. The «Banco de gimmicks» has a
    hundred ideas to start from; the master gives a character more gimmicks than its unique skill (a final phase…)."""

    PARTS = {"name": "Último estandarte", "rule": "eliges a quién atacas", "description": "Un rey con su ejército.",
             "steps": "Orden real: un soldado se pone delante.\n· Se aparta del golpe.", "notes": "Dura todo el combate.",
             "table": "En mesa: una ficha junto a cada soldado.", "counter": "separarlo de su ejército."}

    def enemy(self):
        encounter = Encounter.objects.get(campaign=self.corona, active=True)
        return next(c for c in Combatant.objects.filter(encounter=encounter, character__is_npc=True,
                                                        character__in_party="").select_related("character")
                    if not c.character.copies.exists() and not c.character.friendly)

    def act(self, character, **data):
        self.client.force_login(self.carlos)
        return self.client.post(self.url("sheet_action", character.pk), data, **AJAX)

    def test_written_by_its_parts_and_read_back(self):
        from .dynamics import skill_fields, skill_parts
        from .forms import UniqueSkillForm
        form = UniqueSkillForm(self.PARTS)
        self.assertTrue(form.is_valid(), form.errors)
        text = form.cleaned_data["description"]
        self.assertEqual(text.splitlines(), ["Rompe una regla: eliges a quién atacas.", "Un rey con su ejército.",
                                             "· Orden real: un soldado se pone delante.", "· Se aparta del golpe.",
                                             "Dura todo el combate.", "· En mesa: una ficha junto a cada soldado.",
                                             "· Contra: separarlo de su ejército."])
        parts = skill_parts(text)
        self.assertEqual((parts["rule"], parts["table"], parts["counter"], parts["notes"]),
                         ("Eliges a quién atacas", "Una ficha junto a cada soldado.", "Separarlo de su ejército.",
                          ["Dura todo el combate."]))
        # Back into its fields, to go on writing it.
        self.assertEqual(skill_fields(text), {
            "rule": "eliges a quién atacas", "description": "Un rey con su ejército.",
            "steps": "Orden real: un soldado se pone delante.\nSe aparta del golpe.", "notes": "Dura todo el combate.",
            "table": "una ficha junto a cada soldado.", "counter": "separarlo de su ejército."})
        # A name and nothing it does is refused; a whole text in «description» (an old form) is kept as it is.
        self.assertIn("description", UniqueSkillForm({"name": "X", "rule": "algo"}).errors)
        old = UniqueSkillForm({"name": "X", "description": "Ve en la oscuridad."})
        self.assertTrue(old.is_valid())
        self.assertEqual(old.cleaned_data["description"], "Ve en la oscuridad.")

    def test_the_bank(self):
        from .dynamics import bank, bank_kinds, skill_parts
        entries = bank()
        self.assertGreaterEqual(len(entries), 100)
        self.assertEqual(len({e["key"] for e in entries}), len(entries))
        for entry in entries:  # each breaks a rule, is run by hand and can be beaten
            parts = skill_parts(entry["text"])
            self.assertTrue(parts["rule"] and parts["steps"] and parts["table"] and parts["counter"], entry["key"])
        self.assertEqual(len(bank_kinds()), 10)
        first = entries[0]
        character = self.enemy().character
        self.client.force_login(self.carlos)
        page = self.client.get(self.url("gimmick_bank")).content.decode()
        self.assertIn(f'id="gimmick-{first["key"]}"', page)
        self.assertIn('form="dar-gimmick"', page)
        # Only for masters: a player can neither read it nor give anything.
        self.assertEqual(self.player().get(self.url("gimmick_bank")).status_code, 403)
        give = {"gimmick": first["key"], "personaje": character.pk}
        self.assertEqual(self.player().post(self.url("gimmick_give"), give).status_code, 403)
        # The master gives one to an enemy: one more gimmick (not unique) on its sheet.
        self.client.force_login(self.carlos)
        self.assertRedirects(self.client.post(self.url("gimmick_give"), give),
                             self.url("sheet", character.pk) + "?tab=feats#gimmicks", fetch_redirect_response=False)
        ability = character.abilities.get(name=first["name"])
        self.assertEqual((ability.unique, ability.description), (False, first["text"]))
        self.assertEqual(self.client.post(self.url("gimmick_give"), {**give, "gimmick": "no-existe"}).status_code, 404)

    def test_the_creator_writes_it_by_its_parts(self):
        client = self.player()
        client.post(self.url("creator"), {"paso": 5, "ir": "siguiente", **self.PARTS})
        page = client.get(self.url("creator") + "?paso=5").content.decode()
        self.assertNotIn("data-banco-gimmicks", page)  # the bank is the master's
        self.assertNotIn('id="banco-gimmicks-datos"', page)
        self.assertIn('value="eliges a quién atacas"', page)
        self.assertIn("una ficha junto a cada soldado.", page)
        summary = client.get(self.url("creator") + f"?paso={rules_last_step()}").content.decode()
        self.assertIn('<s class="dinamica-regla-texto">Eliges a quién atacas</s>', summary)

    def test_the_master_adds_changes_and_takes_away_gimmicks(self):
        from .dynamics import skill_parts
        fighter = self.enemy()
        character = fighter.character
        name = "Fase final · Último estandarte"
        self.assertFalse(self.act(character, accion="gimmick_anadir", **{**self.PARTS, "name": name}).json().get("error"))
        row = CharacterAbility.objects.select_related("ability").get(character=character, ability__name=name)
        self.assertFalse(row.ability.unique)
        # Not told as a dynamic (no rule, no table, no counter): it is an ability, not a gimmick.
        self.assertTrue(self.act(character, accion="gimmick_anadir", name="Fuerte", description="Pega fuerte.").json()["error"])
        sheet = self.client.get(self.url("sheet", character.pk) + "?tab=feats").content.decode()
        self.assertIn("Más gimmicks", sheet)
        self.assertIn(name, sheet)
        self.assertIn("data-banco-gimmicks", sheet)
        # In «Habilidades únicas», in its box in the fight and on its card.
        self.assertIn(name, self.client.get(self.url("dynamics")).content.decode())
        self.assertIn(name, self.client.get(self.url("turns_info", fighter.pk), **AJAX).json()["html"])
        self.assertIn(name, self.client.get(self.url("turns"), **AJAX).json()["html"])
        self.act(character, accion="gimmick_editar", valor=row.ability_id,
                 **{**self.PARTS, "name": "Estandarte", "counter": "romperlo."})
        row.ability.refresh_from_db()
        self.assertEqual((row.ability.name, skill_parts(row.ability.description)["counter"]), ("Estandarte", "Romperlo."))
        # Only the master.
        self.player().post(self.url("sheet_action", character.pk), {"accion": "gimmick_quitar", "valor": row.ability_id}, **AJAX)
        self.assertTrue(Ability.objects.filter(pk=row.ability_id).exists())
        self.act(character, accion="gimmick_quitar", valor=row.ability_id)
        self.assertFalse(Ability.objects.filter(pk=row.ability_id).exists())


# ---------------------------------------------------------------------------
# «Ajustes de la mesa»: the campaign's counters, its backdrop and weather, the optional rules (weight and hunger),
# and the timeline changed from itself, with its important events' chronicles
# ---------------------------------------------------------------------------

class CounterDrawingTests(SimpleTestCase):
    """How each kind of counter is drawn (counters.widget), what its thresholds say, and what its buttons send."""

    def counter(self, **fields):
        return Counter(**{"name": "Cordura", "kind": "barra", "minimum": 0, "maximum": 10, "start": 10,
                          "color": "#6B46C1", **fields})

    def test_each_kind_draws_its_own_parts(self):
        pips = counters.widget(self.counter(kind="puntos", maximum=5), 3)
        self.assertEqual([p["on"] for p in pips["pips"]], [True, True, True, False, False])
        clock = counters.widget(self.counter(kind="reloj", maximum=6), 2)
        self.assertEqual([s["on"] for s in clock["segments"]], [True, True, False, False, False, False])
        self.assertTrue(all(s["d"].startswith("M0,0 L") for s in clock["segments"]))
        bar = counters.widget(self.counter(), 4)
        self.assertEqual((bar["pct"], bar["text"], bar["can_less"], bar["can_more"]), (40, "Cordura: 4 de 10", True, True))
        # Always between its minimum and its maximum.
        full = counters.widget(self.counter(), 15)
        self.assertEqual((full["value"], full["can_more"]), (10, False))
        reputation = counters.widget(self.counter(name="Reputación", kind="numero", minimum=-10, maximum=10), -3)
        self.assertEqual((reputation["pct"], reputation["text"]), (35, "Reputación: -3 (de -10 a 10)"))
        # A long range also gets a box to write the number in; pips, clocks and scales are pressed where wanted.
        self.assertTrue(counters.widget(self.counter(kind="numero", maximum=100), 50)["big"])
        self.assertFalse(counters.widget(self.counter(kind="puntos", maximum=20), 5)["big"])
        self.assertFalse(counters.widget(self.counter(), 5)["big"])

    def test_a_scale_names_its_steps(self):
        fear = self.counter(name="Miedo", kind="escala", maximum=3, start=0,
                            levels="0: Calmado\n1: Inquieto: desventaja en Sabiduría.\n3: Aterrado")
        self.assertEqual(counters.step_names(fear), ["Calmado", "Inquieto", "2", "Aterrado"])
        drawn = counters.widget(fear, 1)
        self.assertEqual(drawn["step_name"], "Inquieto")
        self.assertEqual([(s["on"], s["past"]) for s in drawn["steps"]],
                         [(False, True), (True, False), (False, False), (False, False)])
        self.assertEqual(drawn["text"], "Miedo: Inquieto (2 de 4)")
        self.assertEqual(drawn["notes"], ["Inquieto: desventaja en Sabiduría."])
        self.assertEqual((counters.describe(fear, 3), counters.describe(self.counter(), 3)), ("Aterrado", "3"))

    def test_the_thresholds(self):
        levels = "≤3: Asustado\n>=8: Exaltado\n5: Justo en medio\n4-6: Tenso\nsin número: nada"
        self.assertEqual(counters.parse_levels(levels), [("≤", 3, 3, "Asustado"), ("≥", 8, 8, "Exaltado"),
                                                         ("=", 5, 5, "Justo en medio"), ("=", 4, 6, "Tenso")])
        self.assertEqual(counters.notes_for(levels, 2), ["Asustado"])
        self.assertEqual(counters.notes_for(levels, 5), ["Justo en medio", "Tenso"])
        self.assertEqual(counters.notes_for(levels, 9), ["Exaltado"])
        self.assertEqual(counters.notes_for(levels, 7), [])

    def test_its_buttons(self):
        from .views_table import counter_change
        counter = self.counter(pk=7)
        on_sheet = counters.with_actions(counters.widget(counter, 3), sheet=True)
        self.assertEqual((on_sheet["act_less"], on_sheet["act_more"], on_sheet["act_pick"], on_sheet["act_set"]),
                         ("contador_menos:7", "contador_mas:7", "contador_poner:7:", "contador_poner:7"))
        elsewhere = counters.with_actions(counters.widget(counter, 3))
        self.assertEqual((elsewhere["act_less"], elsewhere["act_more"], elsewhere["act_pick"]), ("menos", "mas", "poner:"))
        self.assertEqual([counter_change(4, "menos"), counter_change(4, "mas"), counter_change(4, "poner", "9"),
                          counter_change(4, "poner:2"), counter_change(4, "poner", "mucho")], [3, 5, 9, 2, None])
        with self.assertRaises(Http404):
            counter_change(4, "borrar")

    def test_a_counter_keeps_to_what_it_can_draw(self):
        wrong = [({"maximum": 0}, "maximum"), ({"start": 11}, "start"),
                 ({"kind": "puntos", "maximum": 21, "start": 0}, "maximum"),
                 ({"kind": "reloj", "maximum": 1, "start": 0}, "maximum"),
                 ({"kind": "reloj", "maximum": 13, "start": 0}, "maximum"),
                 ({"kind": "escala", "maximum": 12, "start": 0}, "maximum")]
        for fields, field in wrong:
            with self.subTest(fields=fields), self.assertRaises(ValidationError) as caught:
                self.counter(**fields).clean()
            self.assertIn(field, caught.exception.message_dict)
        self.counter(kind="reloj", maximum=12, start=0).clean()
        self.counter(kind="escala", maximum=11, start=0).clean()


class CounterTests(DemoData):
    """The master's own counters on the campaign's sheets («Cordura» on every one of the party, «Veneno» on the chosen
    ones, a threat clock for the whole party): made from a ready-made one or from the form, changed from the counters
    page, from the strip at the top of every page and from the sheet; the players, only where the master lets them."""

    def master(self):
        self.client.force_login(self.carlos)
        return self.client

    def make(self, **fields):
        chosen = fields.pop("chosen", ())
        counter = Counter.objects.create(**{"campaign": self.corona, "name": "Cordura", "kind": "barra", "minimum": 0,
                                            "maximum": 10, "start": 10, **fields})
        counter.chosen.set(chosen)
        return counter

    def pc(self, name):
        return Character.objects.get(name=name)

    def form_data(self, **fields):
        return {"name": "Cordura", "icon": "🧠", "kind": "barra", "scope": "grupo", "minimum": "0", "maximum": "10",
                "start": "10", "color": "#6B46C1", "description": "", "levels": "≤2: Al borde", "players_see": "on",
                "in_combat": "on", "active": "on", **fields}

    def test_on_which_sheets_each_one_goes(self):
        aria, brom, oswin = self.pc("Aria"), self.pc("Brom"), self.pc("Oswin, el mercader")
        party = self.make()
        everyone = self.make(name="Miedo", scope="todos")
        chosen = self.make(name="Veneno", kind="reloj", maximum=8, start=0, scope="elegidos", chosen=[brom])
        shared = self.make(name="Amenaza", kind="reloj", maximum=6, start=0, scope="compartido")
        self.assertEqual([c.name for c in counters.holders(party, self.corona)], ["Aria", "Brom", "Kaida"])
        self.assertIn(oswin, counters.holders(everyone, self.corona))
        self.assertEqual(counters.holders(chosen, self.corona), [brom])
        self.assertEqual(counters.holders(shared, self.corona), [])
        self.assertEqual([counters.applies_to(c, aria) for c in (party, everyone, chosen, shared)], [True, True, False, False])
        self.assertEqual([counters.applies_to(c, oswin) for c in (party, everyone)], [False, True])

    def test_its_values_start_at_its_start_and_stay_in_range(self):
        aria = self.pc("Aria")
        counter = self.make()
        self.assertEqual(counters.value_for(counter, aria), 10)
        self.assertEqual(counters.set_value(counter, aria, 14), (10, 10))
        self.assertEqual(counters.set_value(counter, aria, -3), (10, 0))
        self.assertEqual(CounterValue.objects.get(counter=counter, character=aria).value, 0)

    def test_a_sheet_brought_from_another_campaign_gets_this_ones_counters(self):
        kioto = Campaign.objects.get(name="Ecos de Kioto")
        hana = self.pc("Hana")
        honour = Counter.objects.create(campaign=kioto, name="Honor", kind="puntos", maximum=5, start=5)
        counters.set_value(honour, hana, 2)
        sanity = self.make()
        self.assertEqual(counters.sheet_counters(self.corona, hana, self.carlos, True), [])  # not one of ours yet
        hana.campaigns.add(self.corona)
        drawn = counters.sheet_counters(self.corona, hana, self.carlos, True)
        self.assertEqual([(w["counter"], w["value"]) for w in drawn], [(sanity, 10)])
        # Its numbers in the other campaign are its own, untouched.
        self.assertEqual([(w["counter"], w["value"]) for w in counters.sheet_counters(kioto, hana, self.carlos, True)],
                         [(honour, 2)])

    def test_only_the_master_sets_the_table(self):
        counter = self.make()
        player = self.player()
        for name in ("table_settings", "counters"):
            self.assertEqual(player.get(self.url(name)).status_code, 403)
        posts = [("table_backdrop", (), {"accion": "preset:bosque"}), ("table_weather", (), {"accion": "encender"}),
                 ("table_rules", (), {"regla": "peso", "valor": "1"}), ("table_hunger_day", (), {}),
                 ("counter_new", (), {"preset": "cordura"}), ("counter_edit", (counter.pk,), self.form_data(name="Mía")),
                 ("counter_action", (counter.pk,), {"accion": "borrar"})]
        for name, args, data in posts:
            with self.subTest(name=name):
                self.assertEqual(player.post(self.url(name, *args), data).status_code, 403)
        self.corona.refresh_from_db()
        self.assertEqual((self.corona.backdrop, self.corona.weather_aid, self.corona.track_weight), ("", False, False))
        self.assertEqual(list(Counter.objects.filter(campaign=self.corona).values_list("name", flat=True)), ["Cordura"])

    def test_a_ready_made_one_in_one_click(self):
        master = self.master()
        response = master.post(self.url("counter_new"), {"preset": "amenaza"})
        clock = Counter.objects.get(campaign=self.corona, name="Reloj de amenaza")
        self.assertRedirects(response, self.url("counters") + f"#contador-{clock.pk}", fetch_redirect_response=False)
        self.assertEqual((clock.kind, clock.scope, clock.minimum, clock.maximum, clock.in_combat), ("reloj", "compartido", 0, 6, True))
        # One for the chosen sheets opens its form, to choose them.
        response = master.post(self.url("counter_new"), {"preset": "veneno"})
        poison = Counter.objects.get(campaign=self.corona, name="Veneno lento")
        self.assertRedirects(response, self.url("counters") + f"?editar={poison.pk}#contador-form",
                             fetch_redirect_response=False)
        master.post(self.url("counter_new"), {"preset": "sed"})
        self.assertFalse(Counter.objects.get(campaign=self.corona, name="Sed").in_combat)  # out of the fights' cards
        self.assertEqual(master.post(self.url("counter_new"), {"preset": "nada"}).status_code, 404)
        page = master.get(self.url("counters")).content.decode()
        self.assertIn(f'id="contador-{clock.pk}"', page)
        self.assertIn("Reloj de amenaza: 0 de 6", page)
        self.assertEqual(page.count('name="preset"'), len(counters.PRESETS))

    def test_made_and_changed_from_its_form(self):
        master = self.master()
        response = master.post(self.url("counter_new"), self.form_data())
        counter = Counter.objects.get(campaign=self.corona, name="Cordura")
        self.assertRedirects(response, self.url("counters") + f"#contador-{counter.pk}", fetch_redirect_response=False)
        self.assertEqual((counter.icon, counter.levels, counter.players_edit, counter.active), ("🧠", "≤2: Al borde", False, True))
        wrong = [{"maximum": "0"}, {"kind": "puntos", "maximum": "30", "start": "0"}, {"kind": "reloj", "maximum": "1", "start": "0"},
                 {"scope": "elegidos"}, {"color": "rojo"}]
        for fields in wrong:
            with self.subTest(fields=fields):
                response = master.post(self.url("counter_new"), self.form_data(name="Mal hecho", **fields))
                self.assertEqual(response.status_code, 400)
                self.assertFalse(Counter.objects.filter(name="Mal hecho").exists())
        brom = self.pc("Brom")
        self.assertContains(master.get(self.url("counters") + f"?editar={counter.pk}"), 'value="Cordura"')
        master.post(self.url("counter_edit", counter.pk), self.form_data(name="Veneno", kind="reloj", maximum="8", start="0",
                                                                         scope="elegidos", chosen=[brom.pk]))
        counter.refresh_from_db()
        self.assertEqual((counter.name, counter.kind, list(counter.chosen.all())), ("Veneno", "reloj", [brom]))

    def test_the_master_changes_a_whole_counter(self):
        aria, brom, kaida = self.pc("Aria"), self.pc("Brom"), self.pc("Kaida")
        first, second = self.make(), self.make(name="Moral", kind="deslizador", start=5)
        master = self.master()

        def act(counter, **data):
            return master.post(self.url("counter_action", counter.pk), data, **AJAX)

        self.assertEqual(act(second, accion="todos_poner", valor="3").json()["target"], "#contadores-lista")
        self.assertEqual({counters.value_for(second, c) for c in (aria, brom, kaida)}, {3})
        self.assertTrue(act(second, accion="todos_poner", valor="").json()["error"])
        act(second, accion="todos_menos")
        self.assertEqual(counters.value_for(second, brom), 2)
        act(second, accion="reiniciar")
        self.assertFalse(CounterValue.objects.filter(counter=second).exists())
        self.assertEqual(counters.value_for(second, brom), 5)
        act(second, accion="subir")
        self.assertEqual(list(Counter.objects.filter(campaign=self.corona).order_by("order", "pk")), [second, first])
        act(first, accion="desactivar")
        first.refresh_from_db()
        self.assertFalse(first.active)
        self.assertEqual([w["counter"] for w in counters.sheet_counters(self.corona, aria, self.lucia, False)], [second])
        act(first, accion="borrar")
        self.assertFalse(Counter.objects.filter(pk=first.pk).exists())
        self.assertEqual(act(second, accion="volar").status_code, 404)

    def test_on_the_counters_page_a_sheet_at_a_time(self):
        aria = self.pc("Aria")
        counter = self.make()
        response = self.master().post(self.url("counter_value", counter.pk),
                                      {"personaje": aria.pk, "accion": "poner", "valor": "4", "donde": "lista"}, **AJAX)
        self.assertEqual(response.json()["target"], "#contadores-lista")
        self.assertEqual(response.json()["msg"], "Cordura (Aria): 10 → 4.")
        self.assertIn("Cordura: 4 de 10", response.json()["html"])
        # Not on a sheet it does not go on, nor one of another campaign.
        for character in (self.pc("Oswin, el mercader"), self.pc("Hana")):
            self.assertEqual(self.client.post(self.url("counter_value", counter.pk),
                                              {"personaje": character.pk, "accion": "mas"}, **AJAX).status_code, 404)

    def test_players_change_only_what_the_master_lets_them(self):
        aria, brom = self.pc("Aria"), self.pc("Brom")
        luck = self.make(name="Suerte", kind="puntos", maximum=3, start=3, players_edit=True)
        sanity = self.make()
        player = self.player()

        def change(counter, character, **data):
            return player.post(self.url("counter_value", counter.pk), {"personaje": character.pk, **data}, **AJAX)

        self.assertEqual(change(sanity, aria, accion="menos").status_code, 404)  # the master's
        self.assertEqual(change(luck, brom, accion="menos").status_code, 404)  # not her character
        self.assertEqual(change(luck, aria, accion="menos").json()["msg"], "Suerte (Aria): 3 → 2.")
        luck.active = False
        luck.save()
        self.assertEqual(change(luck, aria, accion="mas").status_code, 404)  # switched off
        self.assertEqual(counters.value_for(luck, aria), 2)

    def test_the_partys_counter_in_the_strip_of_every_page(self):
        clock = self.make(name="Amenaza", icon="⏳", kind="reloj", maximum=6, start=0, scope="compartido")
        master = self.master()
        page = master.get(self.url("home")).content.decode()
        self.assertIn('id="mesa-franja"', page)
        self.assertIn("Amenaza: 0 de 6", page)
        response = master.post(self.url("counter_value", clock.pk), {"accion": "poner:3", "donde": "franja"}, **AJAX)
        self.assertEqual(response.json()["target"], "#mesa-franja")
        self.assertIn("Amenaza: 3 de 6", response.json()["html"])
        self.assertEqual(counters.value_for(clock, None), 3)
        # The players see it; they change it if the master lets them.
        player = self.player()
        self.assertIn("Amenaza: 3 de 6", player.get(self.url("diary_timeline")).content.decode())
        self.assertEqual(player.post(self.url("counter_value", clock.pk), {"accion": "mas", "donde": "franja"},
                                     **AJAX).status_code, 404)
        clock.players_edit = True
        clock.save()
        player.post(self.url("counter_value", clock.pk), {"accion": "mas", "donde": "franja"}, **AJAX)
        self.assertEqual(counters.value_for(clock, None), 4)
        # Hidden from them: no strip at all (nothing else to show them).
        clock.players_see = False
        clock.save()
        page = player.get(self.url("home")).content.decode()
        self.assertNotIn("Amenaza: 4 de 6", page)
        self.assertNotIn('id="mesa-franja"', page)

    def test_on_the_sheet(self):
        aria = self.pc("Aria")
        luck = self.make(name="Suerte", icon="🍀", kind="puntos", maximum=3, start=3, players_edit=True)
        fear = self.make(name="Miedo", kind="escala", maximum=3, start=0,
                         levels="0: Calmado\n1: Inquieto\n2: Asustado: desventaja en ataques.\n3: Aterrado")
        mark = self.make(name="Marca oscura", players_see=False)
        player = self.player()
        sheet = player.get(self.url("sheet", aria.pk)).content.decode()
        self.assertIn("Contadores de la campaña", sheet)
        self.assertIn("Suerte: 3 de 3", sheet)
        self.assertIn("Miedo: Calmado (1 de 4)", sheet)
        self.assertNotIn("Marca oscura", sheet)

        def act(client, **data):
            return client.post(self.url("sheet_action", aria.pk), data, **AJAX)

        response = act(player, accion=f"contador_poner:{luck.pk}:1")  # a pip pressed
        self.assertEqual(response.json()["msg"], "Suerte: 3 → 1.")
        self.assertIn("Suerte: 1 de 3", response.json()["html"])
        self.assertEqual(act(player, accion=f"contador_mas:{fear.pk}").status_code, 403)  # the master's
        self.assertEqual(act(player, accion=f"contador_mas:{mark.pk}").status_code, 404)  # not for her eyes
        master = self.master()
        response = act(master, accion=f"contador_poner:{fear.pk}", valor="2")
        self.assertEqual(response.json()["msg"], "Miedo: Calmado → Asustado. Asustado: desventaja en ataques.")
        self.assertTrue(act(master, accion=f"contador_poner:{fear.pk}", valor="mucho").json()["error"])
        # On the paper sheet too, in a box of its own.
        User.objects.filter(pk=self.carlos.pk).update(sheet_view="ficha")
        self.assertContains(master.get(self.url("sheet", aria.pk)), 'id="h-contadores" class="hoja-titulo-caja"')

    def test_on_the_fights_cards(self):
        self.make()
        self.make(name="Reputación", kind="numero", minimum=-10, maximum=10, start=0, in_combat=False)
        html = self.master().get(self.url("turns"), **AJAX).json()["html"]
        self.assertIn("carta-contadores", html)
        self.assertIn("Cordura: 10 de 10", html)
        self.assertNotIn("Reputación", html)

    def test_changed_from_a_fights_card(self):
        sanity = self.make(players_edit=True)
        fear = self.make(name="Miedo", kind="puntos", maximum=3, start=0)  # the master's alone to change
        fighter = Combatant.objects.get(encounter__campaign=self.corona, encounter__active=True, character__player=self.lucia)
        hero = fighter.character
        html = self.master().get(self.url("turns"), **AJAX).json()["html"]
        self.assertIn('<input type="hidden" name="donde" value="turnos">', html)
        response = self.master().post(self.url("counter_value", sanity.pk),
                                      {"accion": "menos", "personaje": hero.pk, "donde": "turnos"}, **AJAX).json()
        self.assertEqual(response["target"], "#turnos")
        self.assertEqual(response["msg"], f"Cordura ({hero.name}): 10 → 9.")
        self.assertIn("Cordura: 9 de 10", response["html"])
        # The player of the character: the one they may change has its buttons; the master's, only its drawing.
        player = self.player()
        html = player.get(self.url("turns"), **AJAX).json()["html"]
        card = html[html.index(f'id="combatiente-{fighter.pk}"'):]
        card = card[:card.index("</article>")]
        self.assertIn(f'aria-label="Cordura: uno menos"', card)
        self.assertNotIn(f'aria-label="Miedo: uno más"', card)
        response = player.post(self.url("counter_value", sanity.pk),
                               {"accion": "poner:4", "personaje": hero.pk, "donde": "turnos"}, **AJAX).json()
        self.assertEqual(response["target"], "#turnos")
        self.assertEqual(counters.value_for(sanity, hero), 4)
        self.assertEqual(player.post(self.url("counter_value", fear.pk),
                                     {"accion": "mas", "personaje": hero.pk, "donde": "turnos"}, **AJAX).status_code, 404)


class WeatherPicturesTests(SimpleTestCase):
    """The weather's pictures (manage.py gifs_clima): a light GIF for what falls or blows, on the neutral grey the page
    lays with hard-light, the fog and the clouds that tile, and the frost: a frame open in the middle."""

    def test_every_weather_the_page_draws_has_its_rule_and_its_pictures(self):
        from .management.commands import gifs_clima
        css = (gifs_clima.OUT.parent / "css" / "mesa.css").read_text(encoding="utf-8")
        for weather in ambience.WEATHERS:
            if weather["fx"]:
                self.assertIn(f".clima-{weather['fx']} ", css)
        for name in gifs_clima.GIFS:
            self.assertTrue((gifs_clima.OUT / f"{name}.gif").exists(), name)
            self.assertIn(f'url("../clima/{name}.gif")', css)
        for name in gifs_clima.PICTURES:
            self.assertTrue((gifs_clima.OUT / f"{name}.png").exists(), name)

    def test_drawn_light_looping_and_on_grey(self):
        from django.core.management.base import CommandError
        from PIL import Image
        from .management.commands import gifs_clima
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(gifs_clima, "OUT", Path(folder)):
            call_command("gifs_clima", "lluvia", "escarcha", stdout=io.StringIO())
            path = Path(folder) / "lluvia.gif"
            with Image.open(path) as rain:
                self.assertEqual((rain.n_frames, rain.info["loop"], rain.info["duration"]), (12, 0, 40))
                self.assertEqual(max(rain.convert("RGB").getcolors(65536))[1], (128, 128, 128))  # mostly the grey
            self.assertLess(path.stat().st_size, 150_000)
            with Image.open(Path(folder) / "escarcha.png") as frost:
                frost = frost.convert("RGBA")
                self.assertEqual(frost.getpixel((256, 256))[3], 0)  # the middle: the page, clear
                self.assertGreater(frost.getpixel((4, 508))[3], 150)  # a corner: frost
            with self.assertRaises(CommandError):
                call_command("gifs_clima", "meteoritos", stdout=io.StringIO())


class TableAmbienceTests(DemoData):
    """The campaign's backdrop behind every page (one of ours or the master's own picture, as soft or as strong as
    wanted), the weather at the table with its effects on the game, and the optional rules switched on and off."""

    def master(self):
        self.client.force_login(self.carlos)
        return self.client

    def test_the_backdrop_behind_every_page(self):
        master = self.master()
        response = master.post(self.url("table_backdrop"), {"accion": "preset:japon", "next": self.url("diary_timeline")})
        self.assertRedirects(response, self.url("diary_timeline"), fetch_redirect_response=False)
        self.corona.refresh_from_db()
        self.assertEqual(self.corona.backdrop, "japon")
        for client in (master, self.player()):
            page = client.get(self.url("home")).content.decode()
            self.assertIn('<body class="con-fondo">', page)
            self.assertIn("fondos/japon.svg", page)
        master = self.master()
        master.post(self.url("table_backdrop"), {"accion": "fuerza", "fuerza": "3"})
        self.assertContains(master.get(self.url("home")), "fondo-campana fuerza-3")
        # Only in its campaign.
        kioto = Campaign.objects.get(name="Ecos de Kioto")
        self.assertNotContains(master.get(reverse("home", args=[kioto.pk])), "fondo-campana")
        # The master's own picture wins over the preset; nothing in its address can break out of the CSS.
        master.post(self.url("table_backdrop"), {"accion": "imagen", "imagen": "https://example.com/fondo'(1).jpg"})
        self.corona.refresh_from_db()
        self.assertEqual(ambience.backdrop_of(self.corona), "https://example.com/fondo%27%281%29.jpg")
        self.assertContains(master.get(self.url("home")), "--fondo:url('https://example.com/fondo%27%281%29.jpg')")
        master.post(self.url("table_backdrop"), {"accion": "imagen", "imagen": "no es una imagen"})
        self.corona.refresh_from_db()
        self.assertEqual(self.corona.backdrop_image, "https://example.com/fondo'(1).jpg")
        master.post(self.url("table_backdrop"), {"accion": "ninguno"})
        self.corona.refresh_from_db()
        self.assertEqual((self.corona.backdrop, self.corona.backdrop_image), ("", ""))
        self.assertNotContains(master.get(self.url("home")), "con-fondo")
        for data in ({"accion": "preset:luna"}, {"accion": "fuerza", "fuerza": "9"}, {"accion": "pintar"}):
            self.assertEqual(master.post(self.url("table_backdrop"), data).status_code, 404)

    def test_a_backdrops_framing_is_not_for_the_page(self):
        campaign = Campaign(backdrop="bosque", backdrop_image="https://example.com/a.jpg#encuadre=50,30,1.4")
        self.assertEqual(ambience.backdrop_of(campaign), "https://example.com/a.jpg")
        self.assertTrue(ambience.backdrop_of(Campaign(backdrop="bosque")).endswith("fondos/bosque.svg"))
        self.assertEqual((ambience.backdrop_of(Campaign(backdrop="luna")), ambience.backdrop_of(None)), ("", ""))
        self.assertEqual(len(ambience.BACKDROPS), 29)

    def test_the_settings_page(self):
        page = self.master().get(self.url("table_settings")).content.decode()
        self.assertEqual(page.count('name="accion" value="preset:'), len(ambience.BACKDROPS))
        for weather in ambience.WEATHERS:
            self.assertIn(f'value="{weather["key"]}"', page)

    def test_the_weather_at_the_table_and_what_it_does(self):
        master = self.master()
        master.post(self.url("table_weather"), {"accion": "cambiar", "clima": "tormenta", "completo": "1",
                                                "nota": "  Truenos   sobre el faro ", "dibujar": "on"})
        self.corona.refresh_from_db()
        self.assertEqual((self.corona.weather, self.corona.weather_aid, self.corona.weather_fx, self.corona.weather_note),
                         ("tormenta", True, True, "Truenos sobre el faro"))
        page = self.player().get(self.url("home")).content.decode()
        self.assertIn("tono-tormenta", page)
        self.assertIn('class="clima clima-tormenta"', page)
        self.assertIn("data-clima-movimiento", page)  # each reader chooses whether it moves
        self.assertIn("Truenos sobre el faro", page)
        for effect in ambience.WEATHER_BY_KEY["tormenta"]["effects"]:
            self.assertIn(escape(effect), page)
        self.assertNotIn("mesa-menu", page)  # the master's switches
        master = self.master()
        master.post(self.url("table_weather"), {"accion": "apagar"})
        page = self.player().get(self.url("home")).content.decode()
        self.assertNotIn('id="mesa-franja"', page)
        self.assertNotIn('class="clima ', page)
        # Reminded without drawing it on the page.
        master = self.master()
        master.post(self.url("table_weather"), {"accion": "cambiar", "clima": "lluvia", "completo": "1"})
        page = master.get(self.url("home")).content.decode()
        self.assertIn("tono-lluvia", page)
        self.assertNotIn('class="clima ', page)
        self.assertNotIn("data-clima-movimiento", page)
        # From the strip, back to the page it was changed on (and only to one of ours).
        response = master.post(self.url("table_weather"), {"accion": "cambiar", "clima": "nieve", "next": self.url("map")})
        self.assertRedirects(response, self.url("map"), fetch_redirect_response=False)
        response = master.post(self.url("table_weather"), {"accion": "cambiar", "clima": "nieve", "next": "https://example.com/"})
        self.assertRedirects(response, self.url("table_settings"), fetch_redirect_response=False)
        self.assertEqual(master.post(self.url("table_weather"), {"accion": "cambiar", "clima": "meteoritos"}).status_code, 404)

    def test_the_optional_rules_switched_on_and_off(self):
        master = self.master()
        master.post(self.url("table_rules"), {"regla": "hambre", "valor": "1"})
        master.post(self.url("table_rules"), {"regla": "peso", "valor": "1"})
        self.corona.refresh_from_db()
        self.assertEqual((self.corona.track_hunger, self.corona.track_weight), (True, True))
        hunger = counters.hunger_counter(self.corona)
        self.assertTrue(hunger.active)
        page = master.get(self.url("table_settings")).content.decode()
        self.assertIn("carga-barra", page)  # each one's load
        self.assertIn("Pasa un día", page)
        master.post(self.url("table_rules"), {"regla": "hambre", "valor": "0"})
        hunger.refresh_from_db()
        self.assertFalse(hunger.active)
        self.assertEqual(master.post(self.url("table_rules"), {"regla": "magia", "valor": "1"}).status_code, 404)
        # The rule's own counter is not one of the master's.
        self.assertEqual(master.post(self.url("counter_action", hunger.pk), {"accion": "borrar"}).status_code, 404)
        self.assertNotIn("Días seguidos sin comer", master.get(self.url("counters")).content.decode())


class HungerAndLoadTests(DemoData):
    """The optional rules that count. Hunger (SRD 5.2.1, «Malnutrition»): every day without food counts; the 5th in a
    row, a level of Cansancio, and one more each day after it; eating starts it again. Weight: what each one carries,
    in kg, against its Fuerza (× 2,5: nothing; × 5: «Cargado»; × 7,5: «Muy cargado»; more: it cannot move)."""

    def setUp(self):
        Campaign.objects.filter(pk=self.corona.pk).update(track_hunger=True, track_weight=True)
        self.corona.refresh_from_db()

    def master(self):
        self.client.force_login(self.carlos)
        return self.client

    def act(self, client, character, **data):
        return client.post(self.url("sheet_action", character.pk), data, **AJAX)

    def test_eating_and_the_days_without_food(self):
        aria, brom = Character.objects.get(name="Aria"), Character.objects.get(name="Brom")
        rations = Item.objects.filter(name="Raciones").first()
        Inventory.objects.create(character=aria, item=rations, quantity=2)
        player = self.player()
        sheet = player.get(self.url("sheet", aria.pk)).content.decode()
        self.assertIn('value="comer"', sheet)
        self.assertNotIn('value="pasa_dia"', sheet)  # the master's
        response = self.act(player, aria, accion="comer")
        self.assertEqual(response.json()["msg"], "Aria ha comido una ración.")
        self.assertIn("Ha comido hoy", response.json()["html"])
        self.assertEqual(Inventory.objects.get(character=aria, item=rations).quantity, 1)
        self.assertEqual(self.act(player, aria, accion="pasa_dia").status_code, 403)
        master = self.master()
        response = master.post(self.url("table_hunger_day"), {}, **AJAX)
        self.assertEqual(response.json()["msg"], "Pasa un día. Brom: 1 día sin comer. Kaida: 1 día sin comer.")
        hunger = counters.hunger_counter(self.corona)
        self.assertEqual(counters.value_for(hunger, aria), 0)
        # Four days more without food: on the 5th, Cansancio.
        for _ in range(4):
            self.act(master, aria, accion="pasa_dia")
        self.assertEqual((counters.value_for(hunger, aria), counters.value_for(hunger, brom)), (4, 5))
        self.assertEqual(ActiveEffect.objects.get(character=brom, effect__name="Cansancio").value, 1)
        self.assertFalse(ActiveEffect.objects.filter(character=aria, effect__name="Cansancio").exists())
        self.assertIn("Cansancio", self.act(master, brom, accion="comer_otra").json()["html"])
        self.act(master, brom, accion="pasa_dia")
        self.assertEqual(counters.value_for(hunger, brom), 0)  # it ate: from nothing again
        # Without rations, only «something else».
        player = self.player()
        self.act(player, aria, accion="comer")
        self.assertFalse(Inventory.objects.filter(character=aria, item=rations).exists())
        self.assertEqual(self.act(player, aria, accion="comer").json()["msg"], "Aria no tiene raciones.")
        self.assertEqual(self.act(player, aria, accion="comer_otra").json()["msg"], "Aria ha comido.")
        # Off: nothing counts.
        Campaign.objects.filter(pk=self.corona.pk).update(track_hunger=False)
        self.assertTrue(self.act(player, aria, accion="comer_otra").json()["error"])
        self.assertNotIn('value="comer"', player.get(self.url("sheet", aria.pk)).content.decode())

    def test_the_weight_each_one_carries(self):
        brom = Character.objects.get(name="Brom")  # Fuerza 18: 45, 90 and 135 kg
        Inventory.objects.filter(character=brom).delete()
        sword = Item.objects.create(name="Espadón de prueba", weight=Decimal("3"))
        anvil = Item.objects.create(name="Yunque", weight=Decimal("60"))
        Inventory.objects.create(character=brom, item=Item.objects.create(name="Espadón de Brom", template=sword), quantity=1)
        Inventory.objects.create(character=brom, item=Item.objects.create(name="Piedra rara"), quantity=1)
        load = counters.load_of(brom)  # the copy weighs as its template; the stone, unweighed
        self.assertEqual((load["kg"], load["capacity"], load["level"], load["name"], load["unweighed"]),
                         (Decimal("3.0"), Decimal("135.0"), 0, "Sin carga", ["Piedra rara"]))
        Inventory.objects.create(character=brom, item=anvil, quantity=1)
        load = counters.load_of(brom)
        self.assertEqual((load["level"], load["name"], load["penalty"], load["speed"]), (1, "Cargado", 3, brom.speed - 3))
        Inventory.objects.filter(character=brom, item=anvil).update(quantity=2)
        self.assertEqual(counters.load_of(brom)["level"], 2)
        Inventory.objects.filter(character=brom, item=anvil).update(quantity=3)
        load = counters.load_of(brom)
        self.assertEqual((load["level"], load["name"], load["speed"], load["pct"]), (3, "Sobrecargado", None, 100))
        page = self.master().get(self.url("sheet", brom.pk) + "?tab=inv").content.decode()
        self.assertIn("carga nivel-3", page)
        self.assertIn("183 / 135 kg", page)
        self.assertIn("3 kg", page)
        self.assertIn("sin peso", page)
        Campaign.objects.filter(pk=self.corona.pk).update(track_weight=False)
        page = self.client.get(self.url("sheet", brom.pk) + "?tab=inv").content.decode()
        self.assertNotIn("carga-barra", page)
        self.assertNotIn("sin peso", page)

    def test_kilos_read_well(self):
        from .templatetags.mesa import kg
        self.assertEqual([kg(Decimal(v)) for v in ("0.50", "180.0", "2.5", "12")], ["0,5", "180", "2,5", "12"])


class TimelineEditingTests(DemoData):
    """The timeline changed from itself: each session a stretch of its own colour with its header (pressed: its
    panel, to change it or add to it), each event changed, moved or deleted where it is, and the important ones with a
    screen of their own, their chronicle, with pictures."""

    def master(self):
        self.client.force_login(self.carlos)
        return self.client

    def event(self, title):
        return TimelineEvent.objects.get(campaign=self.corona, title=title)

    def session(self, number):
        return Session.objects.get(campaign=self.corona, number=number)

    def edit_data(self, event, **fields):
        data = {"title": event.title, "kind": event.kind, "session": event.session_id, "description": event.description,
                "secret": event.secret, "world_day": event.world_day, "chronicle": event.chronicle,
                "characters": [c.pk for c in event.characters.all()]}
        if event.hidden:
            data["hidden"] = "on"
        if event.important:
            data["important"] = "on"
        return {**data, **fields}

    def test_a_stretch_chosen_from_its_header(self):
        master = self.master()
        ruins = self.session(6)
        page = master.get(self.url("diary_timeline")).content.decode()
        self.assertIn("tl-tramo", page)
        self.assertIn(f"<b>S6 · </b>{ruins.title}", page)
        response = master.get(self.url("diary_timeline") + f"?sesion={ruins.pk}", **AJAX)
        self.assertEqual(response.json()["target"], "#linea")
        panel = response.json()["html"]
        self.assertIn("tl-panel-tramo", panel)
        self.assertIn(reverse("diary_session_quick", args=[self.corona.pk, ruins.pk]), panel)
        response = master.post(self.url("diary_session_quick", ruins.pk), {"title": "  Bajo   las ruinas ", "world_day": "Día 40"},
                               **AJAX)
        ruins.refresh_from_db()
        self.assertEqual((ruins.title, ruins.world_day), ("Bajo las ruinas", "Día 40"))
        self.assertIn("Bajo las ruinas", response.json()["html"])
        self.assertTrue(master.post(self.url("diary_session_quick", ruins.pk), {"title": " "}, **AJAX).json()["error"])
        # A player reads the stretch, without the master's forms, and cannot change it.
        player = self.player()
        panel = player.get(self.url("diary_timeline") + f"?sesion={ruins.pk}", **AJAX).json()["html"]
        self.assertIn("tl-panel-tramo", panel)
        self.assertNotIn(reverse("diary_session_quick", args=[self.corona.pk, ruins.pk]), panel)
        self.assertEqual(player.post(self.url("diary_session_quick", ruins.pk), {"title": "Mía"}).status_code, 403)

    def test_an_event_changed_and_moved_from_the_line(self):
        master = self.master()
        fire = self.event("Arden los muelles")
        form = master.get(self.url("diary_timeline") + f"?evento={fire.pk}&editar={fire.pk}", **AJAX).json()["html"]
        self.assertIn(reverse("diary_event_edit", args=[self.corona.pk, fire.pk]), form)
        response = master.post(self.url("diary_event_edit", fire.pk),
                               self.edit_data(fire, title="Arden los muelles del sur", session=self.session(2).pk), **AJAX)
        self.assertFalse(response.json()["error"])
        fire.refresh_from_db()
        self.assertEqual((fire.title, fire.session.number), ("Arden los muelles del sur", 2))
        # Not to a session of another campaign.
        elsewhere = Session.objects.exclude(campaign=self.corona).first()
        self.assertTrue(master.post(self.url("diary_event_edit", fire.pk), self.edit_data(fire, session=elsewhere.pk),
                                    **AJAX).json()["error"])
        fire.refresh_from_db()
        self.assertEqual(fire.session.number, 2)
        self.assertEqual(self.player().post(self.url("diary_event_edit", fire.pk), self.edit_data(fire, title="Mío")).status_code, 403)
        self.assertEqual(self.client.post(self.url("diary_event_delete", fire.pk)).status_code, 403)
        response = self.master().post(self.url("diary_event_delete", fire.pk), **AJAX)
        self.assertEqual(response.json()["msg"], "Suceso «Arden los muelles del sur» borrado.")
        self.assertFalse(TimelineEvent.objects.filter(pk=fire.pk).exists())

    def test_an_important_event_and_its_chronicle(self):
        master = self.master()
        crown = self.event("Encuentran la primera mitad de la corona")
        aria = Character.objects.get(name="Aria")
        chronicle_url = reverse("diary_event", args=[self.corona.pk, crown.pk])
        self.assertEqual(self.player().get(chronicle_url).status_code, 404)  # not important yet
        self.master()
        response = master.post(self.url("diary_event_edit", crown.pk),
                               self.edit_data(crown, important="on", chronicle="Bajo el altar, [[Aria]] la ve brillar."), **AJAX)
        self.assertIn(chronicle_url, response.json()["html"])
        self.assertIn("Abrir la crónica", response.json()["html"])
        # Its pictures: the first, its cover.
        act = lambda **data: master.post(reverse("diary_event_chronicle", args=[self.corona.pk, crown.pk]), data, **AJAX)
        self.assertEqual(act(accion="imagen", imagen="https://example.com/altar.jpg", pie="El altar").json()["target"], "#cronica")
        act(accion="imagen", imagen="https://example.com/corona.jpg")
        self.assertTrue(act(accion="imagen", imagen="no es una imagen").json()["error"])
        altar, half = TimelineEventImage.objects.filter(event=crown)
        self.assertEqual(crown.cover, altar)
        act(accion=f"pie:{half.pk}", **{f"pie-{half.pk}": "La mitad de la corona"})
        act(accion=f"subir:{half.pk}")
        half.refresh_from_db()
        self.assertEqual((crown.cover, half.caption), (half, "La mitad de la corona"))
        line = master.get(self.url("diary_timeline") + f"?evento={crown.pk}").content.decode()
        self.assertIn("con-portada", line)
        self.assertIn("https://example.com/corona.jpg", line)
        # The players read it, with its pictures and its links.
        page = self.player().get(chronicle_url).content.decode()
        self.assertIn('id="cronica"', page)
        self.assertIn("https://example.com/altar.jpg", page)
        self.assertIn("La mitad de la corona", page)
        self.assertIn(reverse("sheet", args=[self.corona.pk, aria.pk]), page)
        self.assertNotIn('name="accion" value="guardar"', page)
        self.assertEqual(self.client.post(reverse("diary_event_chronicle", args=[self.corona.pk, crown.pk]),
                                          {"accion": f"quitar:{altar.pk}"}).status_code, 403)
        master = self.master()
        act(accion=f"quitar:{altar.pk}")
        self.assertEqual(list(crown.images.all()), [half])
        # Hidden, or no longer important: not for the players.
        act(accion="guardar", chronicle="Bajo el altar.")
        crown.refresh_from_db()
        self.assertFalse(crown.important)
        self.assertEqual(self.player().get(chronicle_url).status_code, 404)
        self.assertEqual(self.master().get(chronicle_url).status_code, 200)  # the master's, to write it
        hidden = self.event("Lady Morwen sabe que el grupo ha llegado")
        hidden.important = True
        hidden.save()
        self.assertEqual(self.player().get(reverse("diary_event", args=[self.corona.pk, hidden.pk])).status_code, 404)

    def test_no_more_than_its_pictures(self):
        crown = self.event("Encuentran la primera mitad de la corona")
        for n in range(TimelineEventImage.MAX):
            TimelineEventImage.objects.create(event=crown, url=f"https://example.com/{n}.jpg", order=n)
        response = self.master().post(reverse("diary_event_chronicle", args=[self.corona.pk, crown.pk]),
                                      {"accion": "imagen", "imagen": "https://example.com/una-mas.jpg"}, **AJAX)
        self.assertTrue(response.json()["error"])
        self.assertEqual(crown.images.count(), TimelineEventImage.MAX)

# «Configuración»: each user's own settings behind the gear (preferences.py, views_settings.py), and the campaign's,
# for its masters.
class SettingsTests(DemoData):

    @staticmethod
    def form_data(form):
        """What a form sends untouched: the value of each of its fields, with its prefix."""
        data = {}
        for name, field in form.fields.items():
            value = form[name].value()
            if isinstance(value, bool):
                if value:
                    data[form.add_prefix(name)] = "on"
            elif value is not None:
                data[form.add_prefix(name)] = value
        return data

    def settings_data(self, user, **changes):
        from .forms import UserSettingsForm
        data = self.form_data(UserSettingsForm(instance=user, prefix="ajustes"))
        data.update({f"ajustes-{k}": v for k, v in changes.items()})
        return {k: v for k, v in data.items() if v is not False}

    def test_the_gear_is_in_the_header(self):
        page = self.player().get(self.url("home")).content.decode()
        self.assertIn("ajustes-menu", page)
        self.assertIn(reverse("settings"), page)
        self.assertIn(reverse("settings_quick"), page)
        self.assertNotIn(self.url("campaign_config"), page)  # a player: not the campaign's
        self.client.force_login(self.carlos)
        page = self.client.get(self.url("home")).content.decode()
        self.assertIn(self.url("campaign_config"), page)
        self.assertIn(self.url("table_settings"), page)
        # The footer's language form is for those not logged in: the others have it in their settings.
        self.assertNotIn('action="/i18n/setlang/"', page)
        self.client.logout()
        self.assertIn('action="/i18n/setlang/"', self.client.get(reverse("login")).content.decode())

    def test_saving_the_settings(self):
        self.player()
        self.assertEqual(self.client.get(reverse("settings")).status_code, 200)
        response = self.client.post(reverse("settings"), self.settings_data(
            self.lucia, text_size="grande", high_contrast="on", motion="no", first_name="Lu", sheet_view="ficha"))
        self.assertRedirects(response, reverse("settings"), fetch_redirect_response=False)
        self.lucia.refresh_from_db()
        self.assertEqual((self.lucia.text_size, self.lucia.high_contrast, self.lucia.motion, self.lucia.first_name,
                          self.lucia.sheet_view), ("grande", True, "no", "Lu", "ficha"))
        html = self.client.get(self.url("home")).content.decode()
        classes = re.search(r'<html[^>]*class="([^"]*)"', html).group(1).split()
        for name in ("letra-grande", "contraste-alto", "clima-mov-no", "menos-movimiento"):
            self.assertIn(name, classes)
        # Without the backdrop, no layer of weather either.
        self.client.post(reverse("settings"), self.settings_data(self.lucia, show_backdrop=False))
        self.lucia.refresh_from_db()
        self.assertFalse(self.lucia.show_backdrop)
        self.assertNotIn("con-fondo", self.client.get(self.url("home")).content.decode())

    def test_the_language_follows_the_account(self):
        self.player()
        response = self.client.post(reverse("settings"), self.settings_data(self.lucia, language="en"))
        self.assertRedirects(response, "/en" + reverse("settings"), fetch_redirect_response=False)
        # Any page asked for in Spanish goes to the same one in English, and it is in English.
        home = self.url("home")
        self.assertRedirects(self.client.get(home), "/en" + home, fetch_redirect_response=False)
        page = self.client.get("/en" + reverse("settings")).content.decode()
        self.assertIn("Settings", page)
        self.assertIn("Text size", page)
        # Not what is sent, nor AJAX.
        self.assertEqual(self.client.get(home, **AJAX).status_code, 200)
        # Back to Spanish from the gear, on the same page.
        response = self.client.post("/en" + reverse("settings_quick"), {"ajuste": "idioma", "valor": "es", "next": "/en" + home})
        self.assertRedirects(response, home, fetch_redirect_response=False)
        self.assertEqual(self.client.get(home).status_code, 200)
        self.assertEqual(self.client.post(reverse("settings_quick"), {"ajuste": "idioma", "valor": "xx"}).status_code, 404)

    def test_the_gear_changes_text_and_motion_at_once(self):
        self.player()
        quick = reverse("settings_quick")
        answer = self.client.post(quick, {"ajuste": "letra", "valor": "mas"}, **AJAX).json()
        self.assertEqual(answer["text_size"], "grande")
        self.assertIn("letra-grande", answer["classes"])
        self.client.post(quick, {"ajuste": "letra", "valor": "mas"}, **AJAX)
        self.assertEqual(self.client.post(quick, {"ajuste": "letra", "valor": "mas"}, **AJAX).json()["text_size"], "enorme")
        for _ in range(5):
            self.client.post(quick, {"ajuste": "letra", "valor": "menos"}, **AJAX)
        self.lucia.refresh_from_db()
        self.assertEqual(self.lucia.text_size, "pequena")  # never below the smallest
        response = self.client.post(quick, {"ajuste": "movimiento", "valor": "si", "next": self.url("home")})
        self.assertRedirects(response, self.url("home"), fetch_redirect_response=False)
        self.lucia.refresh_from_db()
        self.assertEqual(self.lucia.motion, "si")
        # Never back to another site.
        response = self.client.post(quick, {"ajuste": "movimiento", "valor": "", "next": "https://example.com/"})
        self.assertRedirects(response, reverse("start"), fetch_redirect_response=False)
        self.assertEqual(self.client.post(quick, {"ajuste": "otra"}).status_code, 404)
        self.assertEqual(self.client.get(quick).status_code, 405)

    def test_changing_the_password_keeps_one_logged_in(self):
        self.lucia.set_password("vieja-clave-1")
        self.lucia.save()
        self.player()
        response = self.client.post(reverse("settings"), {
            "parte": "contrasena", "clave-old_password": "vieja-clave-1",
            "clave-new_password1": "Nueva-clave-larga-9", "clave-new_password2": "Nueva-clave-larga-9"})
        self.assertRedirects(response, reverse("settings") + "#contrasena", fetch_redirect_response=False)
        self.lucia.refresh_from_db()
        self.assertTrue(self.lucia.check_password("Nueva-clave-larga-9"))
        self.assertEqual(self.client.get(reverse("settings")).status_code, 200)  # still in
        wrong = self.client.post(reverse("settings"), {"parte": "contrasena", "clave-old_password": "no",
                                                      "clave-new_password1": "a", "clave-new_password2": "a"})
        self.assertEqual(wrong.status_code, 200)
        self.assertTrue(wrong.context["password_form"].errors)

    def test_the_notice_on_logging_in_can_be_turned_off(self):
        Notification.objects.create(campaign=self.corona, recipient=self.lucia, text="Algo para ti")
        self.lucia.set_password("x-clave-1")
        self.lucia.save()

        def said():
            page = self.client.post(reverse("login"), {"username": "lucia", "password": "x-clave-1"}, follow=True)
            self.client.logout()
            return " ".join(str(m) for m in page.context["messages"])

        self.assertIn("Tienes 1 aviso sin leer", said())
        User.objects.filter(pk=self.lucia.pk).update(login_notice=False)
        self.assertNotIn("aviso", said())

    def test_the_profile_photo_name_and_bio(self):
        self.player()
        photo = "https://example.com/lucia.jpg#encuadre=40,30,1.5"
        response = self.client.post(reverse("settings"), self.settings_data(
            self.lucia, avatar=photo, first_name="Lucía", bio="Juego a **Aria**.\n<script>alert(1)</script>"))
        self.assertEqual(response.status_code, 302)
        self.lucia.refresh_from_db()
        self.assertEqual((self.lucia.avatar, self.lucia.display_name), (photo, "Lucía"))
        page = self.client.get(reverse("profile", args=["lucia"])).content.decode()
        self.assertIn('src="https://example.com/lucia.jpg#encuadre=40,30,1.5"', page)
        self.assertIn("object-position:40% 30%", page)  # framed as chosen
        self.assertIn("<b>Aria</b>", page)
        self.assertNotIn("<script>alert(1)</script>", page)
        self.assertIn(reverse("settings") + "#perfil", page)  # one's own: to edit it
        # Their photo in the gear, and in the campaign's people for its masters, with a link to the profile.
        self.assertIn('src="https://example.com/lucia.jpg', self.client.get(self.url("home")).content.decode())
        self.client.force_login(self.carlos)
        config = self.client.get(self.url("campaign_config")).content.decode()
        self.assertIn(reverse("profile", args=["lucia"]), config)
        self.assertIn('src="https://example.com/lucia.jpg', config)
        # A bio too long, or a photo that is not a web address, is not saved.
        self.player()
        response = self.client.post(reverse("settings"), self.settings_data(self.lucia, bio="x" * (User.BIO_MAX + 1)))
        self.assertTrue(response.context["form"].errors["bio"])
        response = self.client.post(reverse("settings"), self.settings_data(self.lucia, avatar="C:\\fotos\\yo.jpg"))
        self.assertTrue(response.context["form"].errors["avatar"])

    def test_a_profile_is_for_those_who_share_a_table(self):
        self.lucia.email = "lucia@example.com"
        self.lucia.bio = "Hola"
        self.lucia.save()
        stranger = User.objects.create_user("forastero", password="x")
        profile = reverse("profile", args=["lucia"])
        self.client.force_login(self.carlos)  # her master
        page = self.client.get(profile)
        self.assertEqual(page.status_code, 200)
        html = page.content.decode()
        self.assertIn("Hola", html)
        self.assertIn(self.corona.name, html)
        self.assertNotIn("lucia@example.com", html)  # her e-mail, only for her
        self.assertNotIn(reverse("settings") + "#perfil", html)
        self.assertIn("lucia@example.com", self.player().get(profile).content.decode())
        self.client.force_login(stranger)
        self.assertEqual(self.client.get(profile).status_code, 404)
        self.assertEqual(self.client.get(reverse("profile", args=["forastero"])).status_code, 200)  # one's own
        self.assertEqual(self.client.get(reverse("profile", args=["nadie"])).status_code, 404)
        self.client.logout()
        self.assertEqual(self.client.get(profile).status_code, 302)  # to log in

    def test_the_campaign_settings_are_for_its_masters(self):
        from .forms import CampaignConfigForm
        config = self.url("campaign_config")
        self.assertEqual(self.player().get(config).status_code, 403)
        self.assertEqual(self.player().post(config, {}).status_code, 403)
        self.client.force_login(self.carlos)
        page = self.client.get(config).content.decode()
        for anchor in ("general", "mesa", "contenido", "ambiente", "reglas", "contadores", "vista", "peligro"):
            self.assertIn(f'id="{anchor}"', page)
        self.assertIn(self.url("campaign_delete"), page)
        self.assertIn(self.url("campaign_setup") + "?paso=", page)
        data = self.form_data(CampaignConfigForm(instance=self.corona, prefix="campana"))
        data.update({"campana-notice": "Próxima sesión: el sábado.", "campana-world_day": "12"})
        response = self.client.post(config, data)
        self.assertRedirects(response, config + "#general", fetch_redirect_response=False)
        self.corona.refresh_from_db()
        self.assertEqual((self.corona.notice, self.corona.world_day), ("Próxima sesión: el sábado.", "12"))
        # The optional rules come back to their part of the page.
        response = self.client.post(self.url("table_rules"), {"regla": "hambre", "valor": "1", "next": config + "#reglas"})
        self.assertRedirects(response, config + "#reglas", fetch_redirect_response=False)
        self.corona.refresh_from_db()
        self.assertTrue(self.corona.track_hunger)


# The master removes anything of their campaign: a scene or one of its messages, a session, an adventure, a map, a
# red thread of the board… Players cannot.
class MasterDeletesTests(DemoData):

    def master(self):
        self.client.force_login(self.carlos)
        return self.client

    def test_scenes_and_their_messages(self):
        from .models import Scene
        scene = Scene.objects.create(campaign=self.corona, title="Taberna")
        first = Post.objects.create(scene=scene, author=self.lucia, text="Hola")
        Post.objects.create(scene=scene, author=self.carlos, text="Bienvenida")
        # A player cannot delete a message (not even theirs) nor the scene.
        self.assertEqual(self.player().post(self.url("diary_post_delete", first.pk)).status_code, 403)
        self.assertEqual(self.player().post(self.url("diary_scene_delete", scene.pk)).status_code, 403)
        self.assertEqual(self.player().get(self.url("diary_scene_edit", scene.pk)).status_code, 403)
        # The master: one message, by AJAX, and the thread comes back without it.
        page = self.master().get(self.url("diary_scene", scene.pk)).content.decode()
        self.assertIn(self.url("diary_post_delete", first.pk), page)
        self.assertIn(self.url("diary_scene_delete", scene.pk), page)
        response = self.master().post(self.url("diary_post_delete", first.pk), **AJAX)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Post.objects.filter(pk=first.pk).exists())
        self.assertEqual(scene.posts.count(), 1)
        # Renamed, then deleted with all it had.
        edit = self.url("diary_scene_edit", scene.pk)
        self.assertEqual(self.client.get(edit).status_code, 200)
        response = self.client.post(edit, {"title": "La taberna del puerto", "is_open": "on"})
        self.assertRedirects(response, self.url("diary_scene", scene.pk), fetch_redirect_response=False)
        scene.refresh_from_db()
        self.assertEqual(scene.title, "La taberna del puerto")
        self.assertIn(self.url("diary_scene_delete", scene.pk), self.client.get(edit).content.decode())
        response = self.client.post(self.url("diary_scene_delete", scene.pk))
        self.assertRedirects(response, self.url("diary_scenes"), fetch_redirect_response=False)
        self.assertFalse(Scene.objects.filter(pk=scene.pk).exists())
        self.assertFalse(Post.objects.filter(scene_id=scene.pk).exists())

    def test_sessions_adventures_and_maps(self):
        from .models import Map
        session = Session.objects.create(campaign=self.corona, number=99, title="Una de más")
        event = TimelineEvent.objects.create(campaign=self.corona, session=session, title="Pasó algo")
        arc = Quest.objects.create(campaign=self.corona, title="El arco", start_session=session)
        mission = Quest.objects.create(campaign=self.corona, title="La misión", parent=arc)
        map_ = Map.objects.create(campaign=self.corona, name="Borrador")
        MapLocation.objects.create(map=map_, name="Aquí", x=10, y=10)
        for url in (self.url("diary_session_delete", session.pk), self.url("diary_quest_delete", arc.pk),
                    self.url("map_delete", map_.pk)):
            self.assertEqual(self.player().post(url).status_code, 403)
        self.master()
        self.assertIn(self.url("diary_session_delete", session.pk),
                      self.client.get(self.url("diary_session_edit", session.pk)).content.decode())
        self.assertIn(self.url("diary_quest_delete", arc.pk),
                      self.client.get(self.url("diary_quest_edit", arc.pk)).content.decode())
        self.assertIn(self.url("map_delete", map_.pk), self.client.get(self.url("map") + f"?mapa={map_.pk}").content.decode())
        self.assertRedirects(self.client.post(self.url("diary_session_delete", session.pk)), self.url("diary"),
                             fetch_redirect_response=False)
        self.assertFalse(Session.objects.filter(pk=session.pk).exists())
        event.refresh_from_db()
        self.assertIsNone(event.session)  # what happened stays, without its session
        self.client.post(self.url("diary_quest_delete", arc.pk))
        self.assertFalse(Quest.objects.filter(pk=arc.pk).exists())
        mission.refresh_from_db()
        self.assertIsNone(mission.parent)  # its missions stay, loose
        self.client.post(self.url("map_delete", map_.pk))
        self.assertFalse(Map.objects.filter(pk=map_.pk).exists())
        self.assertFalse(MapLocation.objects.filter(map_id=map_.pk).exists())

    def test_untying_a_red_thread(self):
        from .models import BoardLink
        a = BoardCard.objects.create(campaign=self.corona, title="El cuchillo")
        b = BoardCard.objects.create(campaign=self.corona, title="El mayordomo", x=10, y=10)
        BoardLink.objects.create(card_a=a, card_b=b)
        action = self.url("diary_card_action", a.pk)
        page = self.master().get(self.url("diary_board") + f"?nota={a.pk}").content.decode()
        self.assertIn('value="desunir"', page)
        self.client.post(action, {"accion": "desunir", "otra": b.pk}, **AJAX)
        self.assertFalse(BoardLink.objects.filter(card_a=a, card_b=b).exists())
        self.assertEqual(BoardCard.objects.filter(pk__in=[a.pk, b.pk]).count(), 2)  # the notes stay
