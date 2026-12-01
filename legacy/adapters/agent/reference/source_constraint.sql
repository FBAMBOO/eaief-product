-- The fixed W02 projection holds one integer. A registered checkpoint key always denotes that revision.
ALTER TABLE pep_source ADD CONSTRAINT m14_checkpoint_binding
CHECK (id NOT LIKE 'checkpoint-%' OR id='checkpoint-' || approved_value::text);
