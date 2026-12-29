namespace Demo.Sql;

public class JoinExpression
{
    public async Task Load(string[] reasons)
    {
        await _db.QueryAsync<int>($"SELECT * FROM dbo.Reason ORDER BY {string.Join(" ", reasons)}");
    }
}
