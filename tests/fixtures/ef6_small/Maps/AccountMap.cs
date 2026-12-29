using Demo.Entities;

namespace Demo.Maps;

public class AccountMap : EntityTypeConfiguration<Account>
{
    public AccountMap()
    {
        ToTable(nameof(Account));
        HasMany(x => x.Roles).WithMany().Map(x => x.ToTable("AccountRole"));
    }
}
