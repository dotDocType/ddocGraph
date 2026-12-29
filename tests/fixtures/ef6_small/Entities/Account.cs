namespace Demo.Entities;

public class Account
{
    public int Id { get; set; }
    public ICollection<Role> Roles { get; set; }
}
