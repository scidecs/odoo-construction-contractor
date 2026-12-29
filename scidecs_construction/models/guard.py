# -*- coding: utf-8 -*-
from odoo import _
from odoo import api, models
from odoo.exceptions import AccessError, UserError

from .compat import in_groups, refuse_values, use_new_icons, without_defaults


class ConstructionGuard(models.AbstractModel):
    """Every model of the app: only the app's own steps set worked out values and states, also through hidden default values."""
    _name = "construction.guard"
    _description = "Construction: protected values"

    _steps = ()  # fields that only the app's own steps may set
    _fixed = ()  # fields that can't change after the record was made

    def _need(self, group):
        if not self.env.su and not self.env.user.has_group(group):
            raise AccessError(_("Your role doesn't allow this step. Ask a manager."))

    def _hidden_fields(self):
        """Fields the user may not see, such as rates for a site supervisor."""
        return {name for name, field in self._fields.items() if field.groups and not in_groups(self.env.user, field.groups)}

    def _check_open(self, names=None):
        """Raise when the record, or the document it belongs to, is closed for changes. ``names``: the fields to change, None when deleting."""

    @api.model
    def default_get(self, names):
        """A form that opens from a column of a board must not show a state that saving refuses."""
        return super(ConstructionGuard, self if self.env.su else without_defaults(self, set(self._steps) | self._hidden_fields())).default_get(names)

    @api.model_create_multi
    def create(self, vals_list):
        if self.env.su:
            return super().create(vals_list)
        for vals in vals_list:
            refuse_values(self, vals, self._steps)
        records = super(ConstructionGuard, without_defaults(self, set(self._steps) | self._hidden_fields())).create(vals_list)
        records._check_open({"id"})
        return records

    def write(self, vals):
        if not self.env.su:
            refuse_values(self, vals, set(self._steps))
            for name in self._fixed:
                if name in vals and any(record[name].id != vals[name] if self._fields[name].type == "many2one" else record[name] != vals[name] for record in self):
                    raise UserError(_("%s can't be changed. Make a new one instead.", self._fields[name]._description_string(self.env)))
            self._check_open(set(vals))
        return super().write(vals)

    def unlink(self):
        if not self.env.su:
            self._check_open()
        return super().unlink()

    @api.model
    def _get_view(self, view_id=None, view_type="form", **options):
        arch, view = super()._get_view(view_id, view_type, **options)
        use_new_icons(arch)
        return arch, view

    def _lock_rows(self):
        """Two people pressing the same button at the same time: the second one waits and then sees the first one's result."""
        self.env.flush_all()
        # an update, not only a lock: the database then refuses the second one's older view of the data, and Odoo starts that step again
        self.env.cr.execute('UPDATE "%s" SET write_date = write_date WHERE id IN %%s' % self._table, [tuple(self.ids)])
        self.invalidate_recordset()

    def _system(self):
        """For steps the user started but has no Odoo role for, such as an invoice or a stock move: without the hidden default values of the call."""
        return self.with_context({key: value for key, value in self.env.context.items() if not key.startswith("default_")}).sudo()

    def _open(self, records, name, context=None):
        action = {"type": "ir.actions.act_window", "name": name, "res_model": records._name, "view_mode": "tree,form", "domain": [("id", "in", records.ids)], "context": context or {}}
        if len(records) == 1:
            action.update(view_mode="form", res_id=records.id)
        return action
