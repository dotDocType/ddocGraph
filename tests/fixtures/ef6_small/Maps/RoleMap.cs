using Demo.Entities;

namespace Demo.Maps;

public class RoleMap : EntityTypeConfiguration<Role>
{
    public RoleMap()
    {
        ToTable("Role");
    }
}
